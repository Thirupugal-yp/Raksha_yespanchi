package handlers

import (
	"archive/zip"
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/bytedance/sonic"
	"github.com/fasthttp/router"
	gateway "github.com/gateway/gateway/core"
	"github.com/gateway/gateway/core/schemas"
	"github.com/gateway/gateway/framework/objectstore"
	"github.com/gateway/gateway/plugins/prompts"
	"github.com/gateway/gateway/transports/gateway-http/lib"
	"github.com/google/uuid"
	"github.com/valyala/fasthttp"
	"gorm.io/gorm"
)

const (
	promptFileMaxRequestBytes = 50 << 20
	promptFileMaxBytes        = 60 << 20
	promptFileTTL             = 24 * time.Hour
	promptFileStorePrefix     = "prompt-repo/generated-files/"
)

var promptFileExtensions = map[string]string{
	"pdf": "pdf", "docx": "docx", "xlsx": "xlsx", "pptx": "pptx",
	"png": "png", "jpg": "jpg", "csv": "csv", "html": "html",
	"json": "json", "md": "md", "txt": "txt", "svg": "svg",
}

type PromptRepoFileHandler struct {
	client       *gateway.Gateway
	config       *lib.Config
	cleanupCount atomic.Uint64

	dbObjectsMu  sync.Mutex
	dbObjectsFor *gorm.DB
	dbObjects    objectstore.ObjectStore
	legacyOnce   sync.Once
}

// objects returns the store that holds library files and generated artifacts: the configured
// S3/GCS object store when present, otherwise a database-backed store so nothing is kept only
// on local disk. It returns nil only when neither is available.
func (h *PromptRepoFileHandler) objects() objectstore.ObjectStore {
	if h == nil || h.config == nil {
		return nil
	}
	if h.config.ObjectStore != nil {
		return h.config.ObjectStore
	}
	if h.config.ConfigStore == nil {
		return nil
	}
	db := h.config.ConfigStore.DB()
	if db == nil {
		return nil
	}
	h.dbObjectsMu.Lock()
	defer h.dbObjectsMu.Unlock()
	if h.dbObjects == nil || h.dbObjectsFor != db {
		h.dbObjects = objectstore.NewDBStore(db)
		h.dbObjectsFor = db
		store := h.dbObjects
		h.legacyOnce.Do(func() { go h.importLegacyLibraryFiles(store) })
	}
	return h.dbObjects
}

type promptRepoFileInput struct {
	Filename string `json:"filename"`
	FileType string `json:"file_type"`
	FileData string `json:"file_data,omitempty"`
	FileID   string `json:"file_id,omitempty"`
}

type promptRepoFileRequest struct {
	Mode               string                `json:"mode"` // "document" or "image"
	Kind               string                `json:"kind"`
	Provider           string                `json:"provider"`
	Model              string                `json:"model"`
	PromptID           string                `json:"prompt_id,omitempty"`
	Instruction        string                `json:"instruction"`
	Context            string                `json:"context,omitempty"`
	Files              []promptRepoFileInput `json:"files,omitempty"`
	PreviousArtifactID string                `json:"previous_artifact_id,omitempty"`
	PreviousFilename   string                `json:"previous_filename,omitempty"`
	ImagePrompt        string                `json:"image_prompt,omitempty"`
	ReferenceImage     string                `json:"reference_image,omitempty"` // base64 image bytes
	ReferenceFilename  string                `json:"reference_filename,omitempty"`
	ImageSize          string                `json:"image_size,omitempty"`
	IncludeImageTool   bool                  `json:"include_image_tool,omitempty"`
}

type promptRepoFileResponse struct {
	Filename      string `json:"filename"`
	ArtifactID    string `json:"artifact_id"`
	DownloadURL   string `json:"download_url"`
	LibraryFileID string `json:"library_file_id,omitempty"`
	LibraryError  string `json:"library_error,omitempty"`
	Summary       string `json:"summary,omitempty"`
}

func NewPromptRepoFileHandler(client *gateway.Gateway, config *lib.Config) *PromptRepoFileHandler {
	return &PromptRepoFileHandler{client: client, config: config}
}

func (h *PromptRepoFileHandler) RegisterRoutes(r *router.Router, middlewares ...schemas.GatewayHTTPMiddleware) {
	// Ensure DB/object store is ready and kick off one-shot legacy disk → store import
	// so multi-node deploys share the library without waiting for the first request.
	_ = h.objects()
	r.POST("/api/prompt-repo/files/generate", lib.ChainMiddlewares(h.generate, middlewares...))
	r.GET("/api/prompt-repo/library/files", lib.ChainMiddlewares(h.listLibraryFiles, middlewares...))
	r.POST("/api/prompt-repo/library/files", lib.ChainMiddlewares(h.uploadLibraryFile, middlewares...))
	r.GET("/api/prompt-repo/library/files/{id}/download", lib.ChainMiddlewares(h.downloadLibraryFile, middlewares...))
	r.DELETE("/api/prompt-repo/library/files/{id}", lib.ChainMiddlewares(h.deleteLibraryFile, middlewares...))
	// The expiring random artifact ID is a download capability. The GET is intentionally
	// headerless so a normal same-domain link click works without custom API-key headers.
	r.GET("/api/prompt-repo/files/{id}/{filename}", h.download)
}

func (h *PromptRepoFileHandler) generate(ctx *fasthttp.RequestCtx) {
	if len(ctx.PostBody()) > promptFileMaxRequestBytes {
		SendError(ctx, fasthttp.StatusRequestEntityTooLarge, "The uploaded files exceed the 50 MB request limit.")
		return
	}
	var request promptRepoFileRequest
	if err := sonic.Unmarshal(ctx.PostBody(), &request); err != nil {
		SendError(ctx, fasthttp.StatusBadRequest, "Invalid file-generation request.")
		return
	}
	request.Kind = strings.ToLower(strings.TrimSpace(request.Kind))
	request.Mode = strings.ToLower(strings.TrimSpace(request.Mode))
	if _, ok := promptFileExtensions[request.Kind]; !ok {
		SendError(ctx, fasthttp.StatusBadRequest, "This file format is not supported by Prompt Repository.")
		return
	}
	if request.Provider == "" || request.Model == "" || request.Model == "*" {
		SendError(ctx, fasthttp.StatusBadRequest, "Choose an AI provider and model that can create files.")
		return
	}
	if len(request.Instruction) > 20000 || len(request.Context) > 60000 || len(request.ImagePrompt) > 20000 || len(request.Files) > 20 {
		SendError(ctx, fasthttp.StatusRequestEntityTooLarge, "The request contains too much text or too many attached files.")
		return
	}
	if request.Mode != "image" && request.Mode != "document" {
		SendError(ctx, fasthttp.StatusBadRequest, "The file-generation mode is invalid.")
		return
	}
	if request.Mode == "image" {
		if request.Kind != "png" && request.Kind != "jpg" {
			SendError(ctx, fasthttp.StatusBadRequest, "Image generation must produce a PNG or JPG file.")
			return
		}
		if strings.TrimSpace(request.ImagePrompt) == "" {
			SendError(ctx, fasthttp.StatusBadRequest, "Describe the image you want to create or edit.")
			return
		}
	}
	requestType := schemas.ResponsesRequest
	if request.Mode == "image" {
		requestType = schemas.ImageGenerationRequest
		if request.ReferenceImage != "" || request.PreviousArtifactID != "" {
			requestType = schemas.ImageEditRequest
		}
	}
	ctx.SetUserValue(schemas.GatewayContextKeyHTTPRequestType, requestType)

	gatewayCtx, cancel := lib.ConvertToGatewayContext(ctx, h.config)
	if gatewayCtx == nil {
		SendError(ctx, fasthttp.StatusBadRequest, "The request could not be authenticated.")
		return
	}
	defer cancel()
	// Propagate prompt/skill headers because /api/prompt-repo/files/generate bypasses TransportPluginMiddleware.
	promptID := strings.TrimSpace(request.PromptID)
	if promptID == "" {
		promptID = strings.TrimSpace(string(ctx.Request.Header.Peek(prompts.PromptIDHeader)))
	}
	if promptID != "" {
		gatewayCtx.SetValue(prompts.PromptIDKey, promptID)
		gatewayCtx.SetValue(schemas.GatewayContextKeySelectedPromptID, promptID)
	}
	if v := strings.TrimSpace(string(ctx.Request.Header.Peek(prompts.PromptVersionHeader))); v != "" {
		gatewayCtx.SetValue(prompts.PromptVersionKey, v)
	}
	if env := strings.TrimSpace(string(ctx.Request.Header.Peek(prompts.PromptEnvironmentHeader))); env != "" {
		gatewayCtx.SetValue(prompts.PromptEnvironmentKey, env)
	}
	if inject := strings.TrimSpace(string(ctx.Request.Header.Peek(prompts.PromptInjectHeader))); inject != "" {
		gatewayCtx.SetValue(prompts.PromptInjectKey, inject)
	}
	if skillID := strings.TrimSpace(string(ctx.Request.Header.Peek(prompts.SkillIDHeader))); skillID != "" {
		gatewayCtx.SetValue(prompts.SkillIDKey, skillID)
	}
	workCtx, workCancel := schemas.NewGatewayContextWithTimeout(gatewayCtx, 4*time.Minute)
	defer workCancel()

	var data []byte
	var contentType string
	var filename string
	var summary string
	var err error
	if request.Mode == "image" {
		data, contentType, filename, err = h.generateImage(workCtx, &request)
	} else {
		data, contentType, filename, summary, err = h.generateDocument(workCtx, &request)
	}
	if err != nil {
		SendError(ctx, fasthttp.StatusBadGateway, err.Error())
		return
	}
	if len(data) == 0 || len(data) > promptFileMaxBytes {
		SendError(ctx, fasthttp.StatusBadGateway, "The generated file is empty or exceeds the 60 MB output limit.")
		return
	}
	if err := validatePromptRepoFile(request.Kind, data); err != nil {
		SendError(ctx, fasthttp.StatusBadGateway, fmt.Sprintf("The generated %s did not pass the file integrity check: %v", strings.ToUpper(request.Kind), err))
		return
	}

	artifactID := fmt.Sprintf("%d_%s", time.Now().Add(promptFileTTL).Unix(), uuid.NewString())
	if err := h.saveArtifact(ctx, artifactID, data); err != nil {
		SendError(ctx, fasthttp.StatusInternalServerError, "The file was created but could not be saved for download.")
		return
	}
	if h.cleanupCount.Add(1)%50 == 0 {
		h.cleanupExpiredArtifacts(ctx)
	}
	if contentType == "" {
		contentType = mime.TypeByExtension("." + request.Kind)
	}
	_ = contentType // The content type is inferred again from the safe filename on download.
	libraryFileID := ""
	libraryError := ""
	if ownerID := promptRepoLibraryOwnerID(ctx, h.config.ConfigStore); ownerID != "" {
		libraryFile, libraryErr := h.saveLibraryFile(ctx, ownerID, filename, contentType, data, "generated")
		if libraryErr != nil {
			libraryError = "The file was created, but could not be saved in your Files section."
		} else {
			libraryFileID = libraryFile.ID
		}
	} else {
		libraryError = "Sign in to save generated files in your Files section."
	}
	response := promptRepoFileResponse{
		Filename:      filename,
		ArtifactID:    artifactID,
		DownloadURL:   "/api/prompt-repo/files/" + artifactID + "/" + url.PathEscape(filename),
		LibraryFileID: libraryFileID,
		LibraryError:  libraryError,
		Summary:       summary,
	}
	SendJSON(ctx, response)
}

func (h *PromptRepoFileHandler) generateDocument(ctx *schemas.GatewayContext, request *promptRepoFileRequest) ([]byte, string, string, string, error) {
	extension := promptFileExtensions[request.Kind]
	useAnthropicCodeExecution := promptRepoUsesAnthropicCodeExecution(ctx, request.Provider, request.Model)
	filename := safePromptRepoFilename(request.PreviousFilename, request.Kind)
	if filename == "" {
		filename = safePromptRepoFilename(request.Instruction, request.Kind)
	}
	if filename == "" {
		filename = "generated-" + request.Kind + "." + extension
	}
	if !strings.HasSuffix(strings.ToLower(filename), "."+extension) {
		filename = strings.TrimSuffix(filename, filepath.Ext(filename)) + "." + extension
	}

	content := make([]schemas.ResponsesMessageContentBlock, 0, len(request.Files)+2)
	prompt := fmt.Sprintf(
		"File type: .%s\nRequest: %s\n\nContext from this conversation:\n%s\n\nCreate a clean, well-structured, professional file using Python in the code interpreter sandbox. Follow the user's requested format, content, layout, and modifications closely. Save exactly one final output with the extension .%s. Do not add any default logo, watermark, or app branding; include a logo only when the user explicitly requests it or supplies one, and use a supplied logo asset itself instead of recreating it. If an original file is supplied, edit that binary directly and preserve its existing content, styling, page/slide layout, formulas, images, and format except for requested changes. If the user requests a format conversion, use the supplied source file as the source of truth. For image-rich PowerPoints, use generated visuals and embed them; if image generation is unavailable, make polished vector visuals with Python and embed them. Do not return Python code or a text explanation in place of the file. Before finishing, reopen the output, check that it is non-empty and valid, verify the requested content and structure, and for PDF/PPTX inspect/render every page or slide for clipping or missing content; repair any issue and save the final output again.",
		extension, request.Instruction, request.Context, extension,
	)
	if useAnthropicCodeExecution {
		prompt += fmt.Sprintf("\n\nSandbox output requirement: You must call the provided code_execution tool. Save the one final file as %q inside $OUTPUT_DIR, then list $OUTPUT_DIR and confirm the file is present and non-empty. Do not finish with a text-only response.", filename)
	}
	if request.PreviousArtifactID != "" {
		previous, err := h.loadArtifact(ctx, request.PreviousArtifactID)
		if err != nil {
			return nil, "", "", "", fmt.Errorf("The previous generated file is unavailable for editing: %w", err)
		}
		if len(previous) > 30<<20 {
			return nil, "", "", "", errors.New("The previous file exceeds the 30 MB editing limit.")
		}
		previousFilename := request.PreviousFilename
		if previousFilename == "" {
			previousFilename = filename
		}
		content = append(content, promptRepoInputFile(previousFilename, mime.TypeByExtension(filepath.Ext(previousFilename)), previous))
	}
	for _, file := range request.Files {
		data, err := h.readInputFile(ctx, request.Provider, request.Model, file)
		if err != nil {
			return nil, "", "", "", err
		}
		if len(data) == 0 || len(data) > 30<<20 {
			return nil, "", "", "", fmt.Errorf("The uploaded file %q is empty or exceeds the 30 MB limit.", file.Filename)
		}
		content = append(content, promptRepoInputFile(safePromptRepoFilename(file.Filename, "bin"), file.FileType, data))
	}
	textBlock := schemas.ResponsesMessageContentBlock{Type: schemas.ResponsesInputMessageContentBlockTypeText, Text: &prompt}
	content = append([]schemas.ResponsesMessageContentBlock{textBlock}, content...)
	role := schemas.ResponsesInputMessageRoleUser
	instructions := "You are a reliable file-editing agent. Use Python in the isolated code interpreter. Read the supplied source file, make only requested changes, and produce one complete file in the requested format. Never add a default logo, watermark, or app branding; include only a logo the user requests or supplies. Never expose code to the user. Validate the result before saving it."
	if useAnthropicCodeExecution {
		instructions += " For every file-generation request, call code_execution and save the final artifact under $OUTPUT_DIR; do not answer with text instead of creating the file."
	}
	params := &schemas.ResponsesParameters{
		Instructions:    schemas.Ptr(instructions),
		MaxOutputTokens: schemas.Ptr(4096),
		MaxToolCalls:    schemas.Ptr(16),
		Tools: []schemas.ResponsesTool{{
			Type:                         schemas.ResponsesToolTypeCodeInterpreter,
			ResponsesToolCodeInterpreter: &schemas.ResponsesToolCodeInterpreter{Container: map[string]string{"type": "auto"}},
		}},
		Include: []string{"code_interpreter_call.outputs"},
	}
	toolChoice := "auto"
	if request.IncludeImageTool {
		params.Tools = append(params.Tools, schemas.ResponsesTool{
			Type: schemas.ResponsesToolTypeImageGeneration,
			ResponsesToolImageGeneration: &schemas.ResponsesToolImageGeneration{
				Size: schemas.Ptr("1536x1024"), Quality: schemas.Ptr("high"),
			},
		})
		params.ToolChoice = &schemas.ResponsesToolChoice{ResponsesToolChoiceStr: &toolChoice}
	} else {
		params.ToolChoice = promptRepoCodeToolChoice(ctx, request.Provider, request.Model)
	}
	resp, gatewayErr := h.client.ResponsesRequest(ctx, &schemas.GatewayResponsesRequest{
		Provider: schemas.ModelProvider(request.Provider),
		Model:    request.Model,
		Input: []schemas.ResponsesMessage{{
			Role:    &role,
			Content: &schemas.ResponsesMessageContent{ContentBlocks: content},
		}},
		Params: params,
	})
	if request.IncludeImageTool && (gatewayErr != nil || resp == nil || resp.Error != nil) {
		// Providers differ in image tool support. Retry the deck in the code sandbox
		// with Python-drawn visuals so that image-tool incompatibility does not block it.
		params.Tools = []schemas.ResponsesTool{{
			Type:                         schemas.ResponsesToolTypeCodeInterpreter,
			ResponsesToolCodeInterpreter: &schemas.ResponsesToolCodeInterpreter{Container: map[string]string{"type": "auto"}},
		}}
		params.ToolChoice = promptRepoCodeToolChoice(ctx, request.Provider, request.Model)
		fallbackInstructions := "You are a reliable file-editing agent. Use Python in the isolated code interpreter, draw presentation visuals with Python graphics libraries when needed, and create a complete PowerPoint with exactly one final output file. Never add default logos or watermarks; use only assets requested or supplied by the user. Do not expose code. Validate and render every slide, repair layout issues, and save the final file."
		if useAnthropicCodeExecution {
			fallbackInstructions += " Call code_execution and save the final PowerPoint under $OUTPUT_DIR; do not answer with text instead of creating the file."
		}
		params.Instructions = schemas.Ptr(fallbackInstructions)
		resp, gatewayErr = h.client.ResponsesRequest(ctx, &schemas.GatewayResponsesRequest{
			Provider: schemas.ModelProvider(request.Provider),
			Model:    request.Model,
			Input: []schemas.ResponsesMessage{{
				Role:    &role,
				Content: &schemas.ResponsesMessageContent{ContentBlocks: content},
			}},
			Params: params,
		})
	}
	if gatewayErr != nil {
		return nil, "", "", "", fmt.Errorf("The provider sandbox could not create the file: %s", safeGatewayMessage(gatewayErr))
	}
	if resp == nil {
		return nil, "", "", "", errors.New("The provider sandbox returned no response.")
	}
	if resp.Error != nil {
		return nil, "", "", "", fmt.Errorf("The provider sandbox failed: %s", responseErrorText(resp.Error))
	}
	containerID, fileID, outputName := promptRepoArtifactReference(resp)
	if containerID == "" {
		stopReason := ""
		if resp.StopReason != nil {
			stopReason = strings.TrimSpace(*resp.StopReason)
		}
		if stopReason != "" {
			return nil, "", "", "", fmt.Errorf("The provider response did not include a code-execution sandbox container (stop reason: %s), so no downloadable file was created.", stopReason)
		}
		return nil, "", "", "", errors.New("The provider response did not include a code-execution sandbox container, so no downloadable file was created.")
	}
	if fileID == "" {
		list, listErr := h.client.ContainerFileListRequest(ctx, &schemas.GatewayContainerFileListRequest{
			Provider: schemas.ModelProvider(request.Provider), ContainerID: containerID, Limit: 100, Order: schemas.Ptr("desc"),
		})
		if listErr != nil {
			return nil, "", "", "", fmt.Errorf("The sandbox created a file, but it could not be located: %s", safeGatewayMessage(listErr))
		}
		if list != nil {
			candidates := append([]schemas.ContainerFileObject(nil), list.Data...)
			sort.Slice(candidates, func(i, j int) bool { return candidates[i].CreatedAt > candidates[j].CreatedAt })
			for _, candidate := range candidates {
				if strings.HasSuffix(strings.ToLower(candidate.Path), "."+extension) {
					fileID, outputName = candidate.ID, candidate.Path
					break
				}
			}
		}
	}
	if fileID == "" {
		return nil, "", "", "", fmt.Errorf("The provider sandbox did not produce a .%s file.", extension)
	}
	fileResp, fileErr := h.client.ContainerFileContentRequest(ctx, &schemas.GatewayContainerFileContentRequest{
		Provider: schemas.ModelProvider(request.Provider), ContainerID: containerID, FileID: fileID,
	})
	if fileErr != nil {
		return nil, "", "", "", fmt.Errorf("The sandbox output could not be downloaded: %s", safeGatewayMessage(fileErr))
	}
	if fileResp == nil || len(fileResp.Content) == 0 {
		return nil, "", "", "", errors.New("The sandbox output file is empty.")
	}
	if outputName != "" {
		filename = safePromptRepoFilename(filepath.Base(outputName), request.Kind)
	}
	if !strings.HasSuffix(strings.ToLower(filename), "."+extension) {
		filename = strings.TrimSuffix(filename, filepath.Ext(filename)) + "." + extension
	}
	return fileResp.Content, fileResp.ContentType, filename, promptRepoResponseSummary(resp), nil
}

func (h *PromptRepoFileHandler) generateImage(ctx *schemas.GatewayContext, request *promptRepoFileRequest) ([]byte, string, string, error) {
	var reference []byte
	if request.ReferenceImage != "" {
		var err error
		reference, err = decodePromptFileData(request.ReferenceImage)
		if err != nil {
			return nil, "", "", errors.New("The reference image could not be read.")
		}
	} else if request.PreviousArtifactID != "" {
		var err error
		reference, err = h.loadArtifact(ctx, request.PreviousArtifactID)
		if err != nil {
			return nil, "", "", fmt.Errorf("The previous image is unavailable for editing: %w", err)
		}
	}
	if len(reference) > 20<<20 {
		return nil, "", "", errors.New("The reference image exceeds the 20 MB edit limit.")
	}
	size := promptRepoImageSize(request.ImageSize)
	format := "png"
	if request.Kind == "jpg" {
		format = "jpeg"
	}
	filename := safePromptRepoFilename(request.Instruction, request.Kind)
	if filename == "" {
		filename = "generated-image." + request.Kind
	}
	var response *schemas.GatewayImageGenerationResponse
	var gatewayErr *schemas.GatewayError
	if len(reference) > 0 {
		response, gatewayErr = h.client.ImageEditRequest(ctx, &schemas.GatewayImageEditRequest{
			Provider: schemas.ModelProvider(request.Provider), Model: request.Model,
			Input:  &schemas.ImageEditInput{Images: []schemas.ImageInput{{Image: reference}}, Prompt: request.ImagePrompt},
			Params: &schemas.ImageEditParameters{Size: &size, Quality: schemas.Ptr("high"), OutputFormat: &format, ResponseFormat: schemas.Ptr("b64_json"), InputFidelity: schemas.Ptr("high")},
		})
	} else {
		response, gatewayErr = h.client.ImageGenerationRequest(ctx, &schemas.GatewayImageGenerationRequest{
			Provider: schemas.ModelProvider(request.Provider), Model: request.Model,
			Input:  &schemas.ImageGenerationInput{Prompt: request.ImagePrompt},
			Params: &schemas.ImageGenerationParameters{N: schemas.Ptr(1), Size: &size, Quality: schemas.Ptr("high"), OutputFormat: &format, ResponseFormat: schemas.Ptr("b64_json")},
		})
	}
	if gatewayErr != nil {
		return nil, "", "", fmt.Errorf("The image provider could not create the image: %s", safeGatewayMessage(gatewayErr))
	}
	if response == nil || len(response.Data) == 0 {
		return nil, "", "", errors.New("The image provider returned no image.")
	}
	image := response.Data[0]
	if image.B64JSON != "" {
		if len(image.B64JSON) > base64.StdEncoding.EncodedLen(promptFileMaxBytes) {
			return nil, "", "", errors.New("The generated image exceeds the 60 MB output limit.")
		}
		data, err := base64.StdEncoding.DecodeString(image.B64JSON)
		if err != nil {
			return nil, "", "", errors.New("The image provider returned invalid image data.")
		}
		contentType := "image/png"
		if request.Kind == "jpg" {
			contentType = "image/jpeg"
		}
		return data, contentType, filename, nil
	}
	if image.URL != "" {
		data, contentType, err := fetchProviderImage(ctx, image.URL)
		if err != nil {
			return nil, "", "", fmt.Errorf("The image was generated but could not be saved from the provider: %w", err)
		}
		return data, contentType, filename, nil
	}
	return nil, "", "", errors.New("The image provider returned no downloadable image data.")
}

func (h *PromptRepoFileHandler) readInputFile(ctx *schemas.GatewayContext, provider string, model string, file promptRepoFileInput) ([]byte, error) {
	if file.FileData != "" {
		return decodePromptFileData(file.FileData)
	}
	if file.FileID != "" {
		response, gatewayErr := h.client.FileContentRequest(ctx, &schemas.GatewayFileContentRequest{
			Provider: schemas.ModelProvider(provider), Model: &model, FileID: file.FileID,
		})
		if gatewayErr != nil {
			return nil, fmt.Errorf("The uploaded file %q could not be opened: %s", file.Filename, safeGatewayMessage(gatewayErr))
		}
		if response == nil {
			return nil, fmt.Errorf("The uploaded file %q returned no data.", file.Filename)
		}
		file.FileType = response.ContentType
		return response.Content, nil
	}
	return nil, fmt.Errorf("The uploaded file %q has no readable file data.", file.Filename)
}

func promptRepoInputFile(filename, fileType string, data []byte) schemas.ResponsesMessageContentBlock {
	if fileType == "" {
		fileType = mime.TypeByExtension(filepath.Ext(filename))
	}
	if fileType == "" {
		fileType = "application/octet-stream"
	}
	encoded := base64.StdEncoding.EncodeToString(data)
	return schemas.ResponsesMessageContentBlock{
		Type: schemas.ResponsesInputMessageContentBlockTypeFile,
		ResponsesInputMessageContentBlockFile: &schemas.ResponsesInputMessageContentBlockFile{
			FileData: &encoded, FileType: &fileType, Filename: &filename,
		},
	}
}

func decodePromptFileData(value string) ([]byte, error) {
	value = strings.TrimSpace(value)
	if comma := strings.Index(value, ","); strings.HasPrefix(strings.ToLower(value), "data:") && comma >= 0 {
		value = value[comma+1:]
	}
	data, err := base64.StdEncoding.DecodeString(value)
	if err != nil {
		return nil, err
	}
	if len(data) > 30<<20 {
		return nil, errors.New("File exceeds the 30 MB input limit.")
	}
	return data, nil
}

func promptRepoUsesAnthropicCodeExecution(ctx *schemas.GatewayContext, provider string, model string) bool {
	return strings.EqualFold(provider, string(schemas.Anthropic)) ||
		strings.EqualFold(provider, "claude") ||
		schemas.IsAnthropicModelFamily(ctx, model)
}

func promptRepoCodeToolChoice(ctx *schemas.GatewayContext, provider string, model string) *schemas.ResponsesToolChoice {
	if promptRepoUsesAnthropicCodeExecution(ctx, provider, model) {
		// Recent Claude models do not accept forced named-tool choices. With only
		// the code interpreter enabled, auto plus explicit instructions lets the
		// model call code_execution without triggering that incompatibility.
		choice := string(schemas.ResponsesToolChoiceTypeAuto)
		return &schemas.ResponsesToolChoice{ResponsesToolChoiceStr: &choice}
	}
	return &schemas.ResponsesToolChoice{
		ResponsesToolChoiceStruct: &schemas.ResponsesToolChoiceStruct{Type: schemas.ResponsesToolChoiceTypeCodeInterpreter},
	}
}

func promptRepoArtifactReference(response *schemas.GatewayResponsesResponse) (containerID, fileID, filename string) {
	if response == nil {
		return "", "", ""
	}
	if response.Container != nil {
		containerID = response.Container.ID
	}
	for _, item := range response.Output {
		if item.ResponsesCodeInterpreterToolCall != nil && item.ResponsesCodeInterpreterToolCall.ContainerID != "" {
			containerID = item.ResponsesCodeInterpreterToolCall.ContainerID
		}
		if item.Content == nil {
			continue
		}
		for _, block := range item.Content.ContentBlocks {
			if block.ResponsesOutputMessageContentText == nil {
				continue
			}
			for _, annotation := range block.ResponsesOutputMessageContentText.Annotations {
				if annotation.FileID == nil || *annotation.FileID == "" {
					continue
				}
				if annotation.Type != "container_file_citation" && annotation.Type != "file_path" && annotation.ContainerID == nil {
					continue
				}
				if annotation.ContainerID != nil && *annotation.ContainerID != "" {
					containerID = *annotation.ContainerID
				}
				fileID = *annotation.FileID
				if annotation.Filename != nil {
					filename = *annotation.Filename
				}
				return containerID, fileID, filename
			}
		}
	}
	return containerID, fileID, filename
}

func promptRepoResponseSummary(response *schemas.GatewayResponsesResponse) string {
	if response == nil {
		return ""
	}
	var parts []string
	for _, item := range response.Output {
		if item.Content == nil {
			continue
		}
		for _, block := range item.Content.ContentBlocks {
			if block.Type == schemas.ResponsesOutputMessageContentTypeText && block.Text != nil {
				parts = append(parts, *block.Text)
			}
		}
	}
	return strings.TrimSpace(strings.Join(parts, "\n"))
}

func responseErrorText(response *schemas.ResponsesResponseError) string {
	if response == nil {
		return "Unknown provider error."
	}
	if response.Message != "" {
		return response.Message
	}
	if response.Code != "" {
		return response.Code
	}
	return "Unknown provider error."
}

func safeGatewayMessage(err *schemas.GatewayError) string {
	if err == nil || err.Error == nil || strings.TrimSpace(err.Error.Message) == "" {
		return "Unknown provider error."
	}
	return err.Error.Message
}

func safePromptRepoFilename(value, kind string) string {
	base := strings.TrimSpace(filepath.Base(strings.ReplaceAll(value, `\`, "/")))
	if base == "" || base == "." || base == string(filepath.Separator) {
		return ""
	}
	base = strings.Map(func(r rune) rune {
		if r < 32 || strings.ContainsRune(`<>:"/\\|?*`, r) {
			return '_'
		}
		return r
	}, base)
	base = strings.Trim(base, " .")
	runes := []rune(base)
	if len(runes) > 120 {
		base = string(runes[:120])
	}
	if filepath.Ext(base) == "" {
		base += "." + promptFileExtensions[kind]
	}
	return base
}

func promptRepoImageSize(size string) string {
	switch size {
	case "1536x1024", "1024x1536", "1024x1024":
		return size
	default:
		return "1024x1024"
	}
}

func (h *PromptRepoFileHandler) saveArtifact(ctx context.Context, id string, data []byte) error {
	if h.objects() != nil {
		return h.objects().Put(ctx, promptFileStorePrefix+id, data, map[string]string{"expires_at": strings.SplitN(id, "_", 2)[0]})
	}
	directory := promptRepoLocalArtifactDirectory()
	if err := os.MkdirAll(directory, 0o700); err != nil {
		return err
	}
	return os.WriteFile(filepath.Join(directory, id+".bin"), data, 0o600)
}

func (h *PromptRepoFileHandler) loadArtifact(ctx context.Context, id string) ([]byte, error) {
	if !validPromptArtifactID(id) {
		return nil, errors.New("The download link has expired or is invalid.")
	}
	if h.objects() != nil {
		data, err := h.objects().Get(ctx, promptFileStorePrefix+id)
		if err != nil {
			return nil, errors.New("The saved file is no longer available.")
		}
		return data, nil
	}
	data, err := os.ReadFile(filepath.Join(promptRepoLocalArtifactDirectory(), id+".bin"))
	if err != nil {
		return nil, errors.New("The saved file is no longer available.")
	}
	return data, nil
}

func validPromptArtifactID(id string) bool {
	parts := strings.SplitN(id, "_", 2)
	if len(parts) != 2 {
		return false
	}
	expiresAt, err := strconv.ParseInt(parts[0], 10, 64)
	if err != nil || time.Now().Unix() > expiresAt {
		return false
	}
	_, err = uuid.Parse(parts[1])
	return err == nil
}

func promptRepoLocalArtifactDirectory() string {
	return filepath.Join(os.TempDir(), "unifai-prompt-repo-generated")
}

func (h *PromptRepoFileHandler) download(ctx *fasthttp.RequestCtx) {
	id := promptRepoRouteValue(ctx, "id")
	filename := safePromptRepoFilename(promptRepoRouteValue(ctx, "filename"), "txt")
	if filename == "" {
		SendError(ctx, fasthttp.StatusBadRequest, "The download filename is invalid.")
		return
	}
	if !validPromptArtifactID(id) {
		SendError(ctx, fasthttp.StatusGone, "This download link has expired. Generate the file again to get a new link.")
		return
	}
	var data []byte
	var err error
	if h.objects() != nil {
		data, err = h.objects().Get(ctx, promptFileStorePrefix+id)
	} else {
		data, err = os.ReadFile(filepath.Join(promptRepoLocalArtifactDirectory(), id+".bin"))
	}
	if err != nil || len(data) == 0 {
		SendError(ctx, fasthttp.StatusNotFound, "The generated file is no longer available.")
		return
	}
	contentType := mime.TypeByExtension(filepath.Ext(filename))
	if contentType == "" {
		contentType = "application/octet-stream"
	}
	// ?inline=1 lets the side panel preview PDFs/images in-browser; default stays attachment for downloads.
	disposition := "attachment"
	if string(ctx.QueryArgs().Peek("inline")) == "1" {
		disposition = "inline"
	}
	contentDisposition := mime.FormatMediaType(disposition, map[string]string{"filename": filename})
	ctx.SetContentType(contentType)
	ctx.Response.Header.Set("Content-Disposition", contentDisposition)
	ctx.Response.Header.Set("Cache-Control", "private, no-store")
	ctx.Response.Header.Set("X-Content-Type-Options", "nosniff")
	ctx.SetStatusCode(fasthttp.StatusOK)
	ctx.SetBody(data)
}

func promptRepoRouteValue(ctx *fasthttp.RequestCtx, key string) string {
	switch value := ctx.UserValue(key).(type) {
	case []byte:
		return string(value)
	case string:
		return value
	default:
		return ""
	}
}

func (h *PromptRepoFileHandler) cleanupExpiredArtifacts(ctx context.Context) {
	if h.objects() != nil {
		objects, err := h.objects().ListByPrefix(ctx, promptFileStorePrefix)
		if err != nil {
			return
		}
		for _, object := range objects {
			id := strings.TrimPrefix(object.Key, promptFileStorePrefix)
			if !validPromptArtifactID(id) {
				_ = h.objects().Delete(ctx, object.Key)
			}
		}
		return
	}
	entries, err := os.ReadDir(promptRepoLocalArtifactDirectory())
	if err != nil {
		return
	}
	for _, entry := range entries {
		if entry.IsDir() || !strings.HasSuffix(entry.Name(), ".bin") {
			continue
		}
		id := strings.TrimSuffix(entry.Name(), ".bin")
		if !validPromptArtifactID(id) {
			_ = os.Remove(filepath.Join(promptRepoLocalArtifactDirectory(), entry.Name()))
		}
	}
}

func validatePromptRepoFile(kind string, data []byte) error {
	if len(data) < 4 {
		return errors.New("file is too small")
	}
	switch kind {
	case "pdf":
		if !bytes.Contains(data[:min(len(data), 1024)], []byte("%PDF-")) || !bytes.Contains(data[max(0, len(data)-2048):], []byte("%%EOF")) {
			return errors.New("PDF header or end marker is missing")
		}
	case "pptx", "docx", "xlsx":
		if data[0] != 'P' || data[1] != 'K' {
			return errors.New("Office file is not a ZIP package")
		}
		archive, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
		if err != nil {
			return err
		}
		files := make(map[string]bool, len(archive.File))
		for _, file := range archive.File {
			files[file.Name] = true
		}
		if !files["[Content_Types].xml"] {
			return errors.New("Office package content types are missing")
		}
		if kind == "pptx" && (!files["ppt/presentation.xml"] || !hasZipPath(files, `^ppt/slides/slide\d+\.xml$`)) {
			return errors.New("PowerPoint presentation or slides are missing")
		}
		if kind == "docx" && !files["word/document.xml"] {
			return errors.New("Word document body is missing")
		}
		if kind == "xlsx" && (!files["xl/workbook.xml"] || !hasZipPath(files, `^xl/worksheets/sheet\d+\.xml$`)) {
			return errors.New("Excel workbook or worksheet is missing")
		}
	case "png":
		if !bytes.HasPrefix(data, []byte{0x89, 'P', 'N', 'G', 0x0d, 0x0a, 0x1a, 0x0a}) {
			return errors.New("PNG signature is invalid")
		}
	case "jpg":
		if data[0] != 0xff || data[1] != 0xd8 || data[len(data)-2] != 0xff || data[len(data)-1] != 0xd9 {
			return errors.New("JPEG signature is invalid")
		}
	case "svg":
		text := strings.ToLower(string(data))
		if !strings.Contains(text, "<svg") || strings.Contains(text, "<script") || strings.Contains(text, "javascript:") || strings.Contains(text, "vbscript:") {
			return errors.New("SVG is invalid or contains active content")
		}
	case "json":
		if !json.Valid(data) {
			return errors.New("JSON syntax is invalid")
		}
	}
	return nil
}

func hasZipPath(paths map[string]bool, pattern string) bool {
	prefix, suffix := "", ".xml"
	switch pattern {
	case `^ppt/slides/slide\d+\.xml$`:
		prefix = "ppt/slides/slide"
	case `^xl/worksheets/sheet\d+\.xml$`:
		prefix = "xl/worksheets/sheet"
	default:
		return false
	}
	for path := range paths {
		if strings.HasPrefix(path, prefix) && strings.HasSuffix(path, suffix) {
			number := strings.TrimSuffix(strings.TrimPrefix(path, prefix), suffix)
			if number != "" {
				if _, err := strconv.Atoi(number); err == nil {
					return true
				}
			}
		}
	}
	return false
}

func fetchProviderImage(parent context.Context, rawURL string) ([]byte, string, error) {
	parsed, err := url.Parse(rawURL)
	if err != nil || parsed.Scheme != "https" || parsed.Hostname() == "" || parsed.User != nil {
		return nil, "", errors.New("provider image URL is not a safe HTTPS URL")
	}
	transport := &http.Transport{DialContext: func(ctx context.Context, network, address string) (net.Conn, error) {
		host, port, err := net.SplitHostPort(address)
		if err != nil {
			return nil, err
		}
		ips, err := net.DefaultResolver.LookupIPAddr(ctx, host)
		if err != nil {
			return nil, err
		}
		var lastErr error
		for _, candidate := range ips {
			if !candidate.IP.IsGlobalUnicast() || candidate.IP.IsPrivate() || candidate.IP.IsLoopback() || candidate.IP.IsLinkLocalUnicast() {
				continue
			}
			connection, dialErr := (&net.Dialer{Timeout: 10 * time.Second}).DialContext(ctx, network, net.JoinHostPort(candidate.IP.String(), port))
			if dialErr == nil {
				return connection, nil
			}
			lastErr = dialErr
		}
		if lastErr != nil {
			return nil, lastErr
		}
		return nil, errors.New("provider image host resolved to a private address")
	}}
	defer transport.CloseIdleConnections()
	client := &http.Client{
		Transport: transport,
		Timeout:   30 * time.Second,
		CheckRedirect: func(request *http.Request, via []*http.Request) error {
			if len(via) > 3 || request.URL.Scheme != "https" || request.URL.User != nil {
				return errors.New("provider image redirect was rejected")
			}
			return nil
		},
	}
	request, err := http.NewRequestWithContext(parent, http.MethodGet, parsed.String(), nil)
	if err != nil {
		return nil, "", err
	}
	response, err := client.Do(request)
	if err != nil {
		return nil, "", err
	}
	defer response.Body.Close()
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return nil, "", fmt.Errorf("provider image download returned HTTP %d", response.StatusCode)
	}
	if response.ContentLength > promptFileMaxBytes {
		return nil, "", errors.New("provider image exceeds the output size limit")
	}
	data, err := io.ReadAll(io.LimitReader(response.Body, promptFileMaxBytes+1))
	if err != nil {
		return nil, "", err
	}
	if len(data) > promptFileMaxBytes {
		return nil, "", errors.New("provider image exceeds the output size limit")
	}
	contentType := response.Header.Get("Content-Type")
	if strings.Contains(contentType, ";") {
		contentType = strings.TrimSpace(strings.SplitN(contentType, ";", 2)[0])
	}
	if !strings.HasPrefix(contentType, "image/") {
		contentType = "image/png"
	}
	return data, contentType, nil
}
