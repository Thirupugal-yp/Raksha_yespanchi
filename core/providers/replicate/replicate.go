// Package providers implements various LLM providers and their utility functions.
// This file contains the replicate provider implementation.
package replicate

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net/http"
	"net/textproto"
	"net/url"
	"strings"
	"time"

	"github.com/bytedance/sonic"
	providerUtils "github.com/gateway/gateway/core/providers/utils"
	schemas "github.com/gateway/gateway/core/schemas"
	"github.com/valyala/fasthttp"
)

// ReplicateProvider implements the Provider interface for Replicate's API.
type ReplicateProvider struct {
	logger               schemas.Logger        // Logger for provider operations
	client               *fasthttp.Client      // HTTP client for unary API requests (ReadTimeout bounds overall response)
	streamingClient      *fasthttp.Client      // HTTP client for streaming API requests (no ReadTimeout; idle governed by NewIdleTimeoutReader)
	networkConfig        schemas.NetworkConfig // Network configuration including extra headers
	sendBackRawRequest   bool                  // Whether to include raw request in GatewayResponse
	sendBackRawResponse  bool                  // Whether to include raw response in GatewayResponse
	customProviderConfig *schemas.CustomProviderConfig
}

// NewReplicateProvider creates a new Replicate provider instance.
// It initializes the HTTP client with the provided configuration and sets up response pools.
// The client is configured with timeouts, concurrency limits, and optional proxy settings.
func NewReplicateProvider(config *schemas.ProviderConfig, logger schemas.Logger) (*ReplicateProvider, error) {
	config.CheckAndSetDefaults()

	requestTimeout := time.Second * time.Duration(config.NetworkConfig.DefaultRequestTimeoutInSeconds)
	client := &fasthttp.Client{
		ReadTimeout:         requestTimeout,
		WriteTimeout:        requestTimeout,
		MaxConnsPerHost:     config.NetworkConfig.MaxConnsPerHost,
		MaxIdleConnDuration: 30 * time.Second,
		MaxConnWaitTimeout:  requestTimeout,
		MaxConnDuration:     time.Second * time.Duration(schemas.DefaultMaxConnDurationInSeconds),
		ConnPoolStrategy:    fasthttp.FIFO,
	}

	// Configure proxy and retry policy
	client = providerUtils.ConfigureProxy(client, config.ProxyConfig, logger)
	client = providerUtils.ConfigureDialer(client, config.NetworkConfig.AllowPrivateNetwork)
	client = providerUtils.ConfigureTLS(client, config.NetworkConfig, logger)
	streamingClient := providerUtils.BuildStreamingClient(client)
	config.NetworkConfig.BaseURL = providerUtils.NormalizeOpenAICompatibleBaseURL(config.NetworkConfig.BaseURL)

	if config.NetworkConfig.BaseURL == "" {
		config.NetworkConfig.BaseURL = replicateAPIBaseURL
	}

	return &ReplicateProvider{
		logger:               logger,
		client:               client,
		streamingClient:      streamingClient,
		networkConfig:        config.NetworkConfig,
		sendBackRawRequest:   config.SendBackRawRequest,
		sendBackRawResponse:  config.SendBackRawResponse,
		customProviderConfig: config.CustomProviderConfig,
	}, nil
}

// GetProviderKey returns the provider identifier for Replicate.
func (provider *ReplicateProvider) GetProviderKey() schemas.ModelProvider {
	return schemas.Replicate
}

// buildRequestURL builds the request URL with custom provider config support
func (provider *ReplicateProvider) buildRequestURL(ctx *schemas.GatewayContext, defaultPath string, requestType schemas.RequestType) string {
	path, isCompleteURL := providerUtils.GetRequestPath(ctx, defaultPath, provider.customProviderConfig, requestType)
	if isCompleteURL {
		return path
	}
	return provider.networkConfig.BaseURL + path
}

const (
	replicateAPIBaseURL = "https://api.replicate.com"
	pollingInterval     = 2 * time.Second
)

// useDeploymentsEndpoint returns whether the request should target the
// Replicate deployments endpoint vs the predictions endpoint.
//
// Priority: per-alias ReplicateAliasCfg.UseDeploymentsEndpoint (when set) >
// key-level ReplicateKeyConfig.UseDeploymentsEndpoint. The override lets one
// Replicate API token route some aliases through the deployments endpoint
// (e.g. production-pinned models) while others use the predictions endpoint
// (e.g. experimental versioned models).
//
// Nil ReplicateKeyConfig and missing alias both default to false (predictions).
func useDeploymentsEndpoint(ctx *schemas.GatewayContext, key schemas.Key) bool {
	if ra := schemas.GetResolvedAlias(ctx); ra != nil && ra.Config != nil && ra.Config.ReplicateAliasCfg != nil && ra.Config.ReplicateAliasCfg.UseDeploymentsEndpoint != nil {
		return *ra.Config.ReplicateAliasCfg.UseDeploymentsEndpoint
	}
	return key.ReplicateKeyConfig != nil && key.ReplicateKeyConfig.UseDeploymentsEndpoint
}

// createPrediction creates a new prediction on Replicate API
// Supports both sync (with Prefer: wait header) and async modes
// stripPrefer should be true for streaming requests to exclude the Prefer header
func createPrediction(
	ctx *schemas.GatewayContext,
	client *fasthttp.Client,
	jsonBody []byte,
	key schemas.Key,
	url string,
	extraHeaders map[string]string,
	stripPrefer bool,
	logger schemas.Logger,
	sendBackRawRequest bool,
	sendBackRawResponse bool,
) (*ReplicatePredictionResponse, interface{}, time.Duration, map[string]string, *schemas.GatewayError) {
	// Create request
	req := fasthttp.AcquireRequest()
	resp := fasthttp.AcquireResponse()
	defer fasthttp.ReleaseRequest(req)
	defer fasthttp.ReleaseResponse(resp)

	// Set URL
	req.SetRequestURI(url)
	req.Header.SetMethod(http.MethodPost)
	req.Header.SetContentType("application/json")

	// Set authorization header
	if value := key.Value.GetValue(); value != "" {
		req.Header.Set("Authorization", "Bearer "+value)
	}

	// Set any extra headers from network config
	// Strip Prefer header for streaming requests to ensure async mode
	headersToUse := extraHeaders
	if stripPrefer {
		headersToUse = stripPreferHeader(extraHeaders)
	}
	providerUtils.SetExtraHeaders(ctx, req, headersToUse, nil)

	if !providerUtils.ApplyLargePayloadRequestBodyWithModelNormalization(ctx, req, schemas.Replicate) {
		req.SetBody(jsonBody)
	}

	// Make request
	latency, gatewayErr, wait := providerUtils.MakeRequestWithContext(ctx, client, req, resp)
	defer wait()
	if gatewayErr != nil {
		return nil, nil, latency, nil, gatewayErr
	}

	// Extract provider response headers before releasing the response
	providerResponseHeaders := providerUtils.ExtractProviderResponseHeaders(resp)

	// Handle error response
	if resp.StatusCode() != fasthttp.StatusOK && resp.StatusCode() != fasthttp.StatusCreated {
		logger.Debug(fmt.Sprintf("error from replicate provider: %s", string(resp.Body())))
		return nil, nil, latency, providerResponseHeaders, providerUtils.SetErrorLatency(parseReplicateError(resp.Body(), resp.StatusCode()), latency)
	}

	// Parse response
	body, decodeErr := providerUtils.CheckAndDecodeBody(resp)
	if decodeErr != nil {
		return nil, nil, latency, providerResponseHeaders, providerUtils.NewGatewayOperationError(schemas.ErrProviderResponseDecode, decodeErr)
	}

	var prediction ReplicatePredictionResponse
	_, rawResponse, gatewayErr := providerUtils.HandleProviderResponse(body, &prediction, jsonBody, providerUtils.ShouldSendBackRawRequest(ctx, sendBackRawRequest), providerUtils.ShouldSendBackRawResponse(ctx, sendBackRawResponse))
	if gatewayErr != nil {
		return nil, nil, latency, providerResponseHeaders, gatewayErr
	}

	return &prediction, rawResponse, latency, providerResponseHeaders, nil
}

// getPrediction retrieves the current state of a prediction
func getPrediction(
	ctx *schemas.GatewayContext,
	client *fasthttp.Client,
	predictionURL string,
	key schemas.Key,
	logger schemas.Logger,
	sendBackRawResponse bool,
) (*ReplicatePredictionResponse, interface{}, map[string]string, *schemas.GatewayError) {
	// Create request
	req := fasthttp.AcquireRequest()
	resp := fasthttp.AcquireResponse()
	defer fasthttp.ReleaseRequest(req)
	defer fasthttp.ReleaseResponse(resp)

	// Set URL
	req.SetRequestURI(predictionURL)
	req.Header.SetMethod(http.MethodGet)

	// Set authorization header
	if value := key.Value.GetValue(); value != "" {
		req.Header.Set("Authorization", "Bearer "+value)
	}

	// Make request
	latency, gatewayErr, wait := providerUtils.MakeRequestWithContext(ctx, client, req, resp)
	defer wait()
	if gatewayErr != nil {
		return nil, nil, nil, gatewayErr
	}

	// Extract provider response headers before releasing the response
	providerResponseHeaders := providerUtils.ExtractProviderResponseHeaders(resp)

	// Handle error response
	if resp.StatusCode() != fasthttp.StatusOK {
		logger.Debug(fmt.Sprintf("error from replicate provider: %s", string(resp.Body())))
		return nil, nil, providerResponseHeaders, providerUtils.SetErrorLatency(parseReplicateError(resp.Body(), resp.StatusCode()), latency)
	}

	// Parse response
	body, err := providerUtils.CheckAndDecodeBody(resp)
	if err != nil {
		return nil, nil, providerResponseHeaders, providerUtils.NewGatewayOperationError(schemas.ErrProviderResponseDecode, err)
	}

	prediction := &ReplicatePredictionResponse{}
	_, rawResponse, gatewayErr := providerUtils.HandleProviderResponse(body, prediction, nil, false, sendBackRawResponse)
	if gatewayErr != nil {
		return nil, nil, providerResponseHeaders, gatewayErr
	}

	return prediction, rawResponse, providerResponseHeaders, nil
}

// pollPrediction polls a prediction URL until it reaches a terminal state or timeout
func pollPrediction(
	ctx *schemas.GatewayContext,
	client *fasthttp.Client,
	predictionURL string,
	key schemas.Key,
	timeoutSeconds int,
	logger schemas.Logger,
	sendBackRawResponse bool,
) (*ReplicatePredictionResponse, interface{}, map[string]string, *schemas.GatewayError) {
	// Create context with timeout
	pollCtx, cancel := schemas.NewGatewayContextWithTimeout(ctx, time.Duration(timeoutSeconds)*time.Second)
	defer cancel()

	ticker := time.NewTicker(pollingInterval)
	defer ticker.Stop()

	// Poll immediately first time
	prediction, rawResponse, providerResponseHeaders, err := getPrediction(pollCtx, client, predictionURL, key, logger, sendBackRawResponse)
	if err != nil {
		return nil, nil, providerResponseHeaders, err
	}

	// If already in terminal state, return immediately
	if isTerminalStatus(prediction.Status) {
		return prediction, rawResponse, providerResponseHeaders, checkForErrorStatus(prediction)
	}

	logger.Debug(fmt.Sprintf("polling replicate prediction %s, status: %s", prediction.ID, prediction.Status))

	// Continue polling until terminal state or timeout
	for {
		select {
		case <-pollCtx.Done():
			return nil, nil, providerResponseHeaders, providerUtils.NewGatewayOperationError(
				schemas.ErrProviderRequestTimedOut,
				fmt.Errorf("prediction polling timed out after %d seconds", timeoutSeconds))
		case <-ticker.C:
			prediction, rawResponse, providerResponseHeaders, err = getPrediction(pollCtx, client, predictionURL, key, logger, sendBackRawResponse)
			if err != nil {
				return nil, nil, providerResponseHeaders, err
			}

			logger.Debug(fmt.Sprintf("prediction %s status: %s", prediction.ID, prediction.Status))

			if isTerminalStatus(prediction.Status) {
				return prediction, rawResponse, providerResponseHeaders, checkForErrorStatus(prediction)
			}
		}
	}
}

// listDeploymentsByKey performs a list deployments request for a single key.
// Deployments are account-specific, so this needs to be called per key.
func (provider *ReplicateProvider) listDeploymentsByKey(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayListModelsRequest) (*schemas.GatewayListModelsResponse, *schemas.GatewayError) {
	providerName := provider.GetProviderKey()
	client := provider.client
	extraHeaders := provider.networkConfig.ExtraHeaders

	if !useDeploymentsEndpoint(ctx, key) {
		return ToGatewayListModelsResponse(
			&ReplicateDeploymentListResponse{},
			providerName,
			key.Models,
			key.BlacklistedModels,
			key.Aliases,
			request.Unfiltered,
		), nil
	}

	// Build deployments URL
	deploymentsURL := provider.buildRequestURL(ctx, "/v1/deployments", schemas.ListModelsRequest)

	// Initialize pagination variables
	currentURL := deploymentsURL
	allDeployments := []ReplicateDeployment{}

	// Follow pagination until there are no more pages
	for currentURL != "" {
		// Create request
		req := fasthttp.AcquireRequest()
		resp := fasthttp.AcquireResponse()

		// Set up request
		req.SetRequestURI(currentURL)
		req.Header.SetMethod(http.MethodGet)
		req.Header.SetContentType("application/json")

		// Set authorization header if key is provided
		if key.Value.GetValue() != "" {
			req.Header.Set("Authorization", "Bearer "+key.Value.GetValue())
		}

		// Set extra headers from network config
		providerUtils.SetExtraHeaders(ctx, req, extraHeaders, nil)

		// Make request
		latency, gatewayErr, wait := providerUtils.MakeRequestWithContext(ctx, client, req, resp)

		// Release resources
		wait()
		fasthttp.ReleaseRequest(req)

		if gatewayErr != nil {
			fasthttp.ReleaseResponse(resp)
			return nil, gatewayErr
		}

		// Handle error response
		if resp.StatusCode() != fasthttp.StatusOK {
			errorResponse := providerUtils.SetErrorLatency(parseReplicateError(resp.Body(), resp.StatusCode()), latency)
			fasthttp.ReleaseResponse(resp)
			return nil, errorResponse
		}

		ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerUtils.ExtractProviderResponseHeaders(resp))

		// Make a copy of the response body before releasing
		bodyCopy := make([]byte, len(resp.Body()))
		copy(bodyCopy, resp.Body())

		fasthttp.ReleaseResponse(resp)

		// Parse response from the copy
		var pageResponse ReplicateDeploymentListResponse
		if err := sonic.Unmarshal(bodyCopy, &pageResponse); err != nil {
			return nil, providerUtils.NewGatewayOperationError(
				"failed to parse deployments response",
				err)
		}

		// Append results from this page
		allDeployments = append(allDeployments, pageResponse.Results...)

		// Check if there's a next page
		if pageResponse.Next != nil && *pageResponse.Next != "" {
			currentURL = *pageResponse.Next
		} else {
			currentURL = ""
		}
	}

	// Wrap deployments in response structure
	deploymentsResponse := &ReplicateDeploymentListResponse{
		Results: allDeployments,
	}

	// Convert deployments to Gateway response (no public models here)
	response := ToGatewayListModelsResponse(
		deploymentsResponse,
		providerName,
		key.Models,
		key.BlacklistedModels,
		key.Aliases,
		request.Unfiltered,
	)

	return response, nil
}

// ListModels performs a list models request to Replicate's API.
func (provider *ReplicateProvider) ListModels(ctx *schemas.GatewayContext, keys []schemas.Key, request *schemas.GatewayListModelsRequest) (*schemas.GatewayListModelsResponse, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.ListModelsRequest); err != nil {
		return nil, err
	}

	if provider.networkConfig.BaseURL == "" {
		return nil, providerUtils.NewConfigurationError("base_url is not set")
	}

	startTime := time.Now()

	response, err := providerUtils.HandleMultipleListModelsRequests(
		ctx,
		keys,
		request,
		provider.listDeploymentsByKey,
	)
	if err != nil {
		return nil, err
	}

	// Update metadata with total latency
	latency := time.Since(startTime)
	response.ExtraFields.Latency = latency.Milliseconds()

	return response, nil
}

// TextCompletion performs a text completion request to the replicate API.
func (provider *ReplicateProvider) TextCompletion(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayTextCompletionRequest) (*schemas.GatewayTextCompletionResponse, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.TextCompletionRequest); err != nil {
		return nil, err
	}

	// build replicate request
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) { return ToReplicateTextRequest(request) })
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Check for Prefer: wait header from context for sync mode
	isSync := parsePreferHeader(provider.networkConfig.ExtraHeaders)

	// Build prediction URL based on model type (version ID or model name)
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.TextCompletionRequest,
		useDeploymentsEndpoint(ctx, key),
	)

	// create prediction
	prediction, rawResponse, latency, providerResponseHeaders, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		false,
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// if not sync, poll until done
	if !isSync && !isTerminalStatus(prediction.Status) {
		prediction, rawResponse, providerResponseHeaders, err = pollPrediction(
			ctx,
			provider.client,
			prediction.URLs.Get,
			key,
			provider.networkConfig.DefaultRequestTimeoutInSeconds,
			provider.logger,
			providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse),
		)
		if err != nil {
			return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
		}
	}

	// Check for terminal error status (failed/canceled) after sync mode or polling
	if err := checkForErrorStatus(prediction); err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	if providerResponseHeaders != nil {
		ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)
	}

	// Convert to Gateway response
	gatewayResponse := prediction.ToGatewayTextCompletionResponse()

	// Set extra fields
	gatewayResponse.ExtraFields.Latency = latency.Milliseconds()
	gatewayResponse.ExtraFields.ProviderResponseHeaders = providerResponseHeaders
	if providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest) {
		providerUtils.ParseAndSetRawRequest(&gatewayResponse.ExtraFields, jsonData)
	}
	if providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse) {
		gatewayResponse.ExtraFields.RawResponse = rawResponse
	}

	return gatewayResponse, nil
}

// TextCompletionStream performs a streaming text completion request to replicate's API.
// It formats the request, sends it to replicate, and processes the response.
// Returns a channel of GatewayStream objects or an error if the request fails.
func (provider *ReplicateProvider) TextCompletionStream(ctx *schemas.GatewayContext, postHookRunner schemas.PostHookRunner, postHookSpanFinalizer func(context.Context), key schemas.Key, request *schemas.GatewayTextCompletionRequest) (chan *schemas.GatewayStreamChunk, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.TextCompletionStreamRequest); err != nil {
		return nil, err
	}

	// Convert Gateway request to Replicate format with streaming enabled
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) {
			replicateReq, err := ToReplicateTextRequest(request)
			if err != nil {
				return nil, err
			}
			replicateReq.Stream = schemas.Ptr(true)
			return replicateReq, nil
		})
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Build prediction URL based on model type (version ID or model name)
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.TextCompletionStreamRequest,
		useDeploymentsEndpoint(ctx, key),
	)

	startTime := time.Now()
	// Create prediction
	prediction, _, latency, _, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		true, // Streaming request, strip Prefer header for async mode
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Verify stream URL is available
	if prediction.URLs == nil || prediction.URLs.Stream == nil || *prediction.URLs.Stream == "" {
		gatewayErr := providerUtils.NewGatewayOperationError(
			"stream URL not available in prediction response",
			fmt.Errorf("prediction response missing stream URL"))
		return nil, providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	streamURL := *prediction.URLs.Stream

	// Connect to stream URL
	_, resp, gatewayErr := listenToReplicateStreamURL(ctx, provider.streamingClient, streamURL, key)
	if gatewayErr != nil {
		return nil, providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Store provider response headers in context for transport layer
	ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerUtils.ExtractProviderResponseHeaders(resp))

	// Large payload streaming passthrough — pipe raw upstream SSE to client
	if providerUtils.SetupStreamingPassthrough(ctx, resp) {
		responseChan := make(chan *schemas.GatewayStreamChunk)
		providerUtils.CloseStream(ctx, responseChan)
		return responseChan, nil
	}

	// Create response channel
	responseChan := make(chan *schemas.GatewayStreamChunk, schemas.DefaultStreamBufferSize)

	providerUtils.SetStreamIdleTimeoutIfEmpty(ctx, provider.networkConfig.StreamIdleTimeoutInSeconds)

	// Start streaming in a goroutine
	go func() {
		defer providerUtils.EnsureStreamFinalizerCalled(ctx, postHookSpanFinalizer)
		defer func() {
			if ctx.Err() == context.Canceled {
				providerUtils.HandleStreamCancellation(ctx, postHookRunner, responseChan, provider.logger, postHookSpanFinalizer, jsonData)
			} else if ctx.Err() == context.DeadlineExceeded {
				providerUtils.HandleStreamTimeout(ctx, postHookRunner, responseChan, provider.logger, postHookSpanFinalizer, jsonData)
			}
			providerUtils.CloseStream(ctx, responseChan)
		}()
		defer providerUtils.ReleaseStreamingResponse(ctx, resp)

		// Decompress gzip-encoded streams transparently (no-op for non-gzip)
		reader, releaseGzip := providerUtils.DecompressStreamBody(resp)
		defer releaseGzip()

		// Wrap reader with idle timeout to detect stalled streams.
		reader, stopIdleTimeout := providerUtils.NewIdleTimeoutReader(reader, resp.BodyStream(), providerUtils.GetStreamIdleTimeout(ctx), ctx)
		defer stopIdleTimeout()

		// Setup cancellation handler to close the raw network stream on ctx cancellation,
		// which immediately unblocks any in-progress read (including reads blocked inside a gzip decompression layer).
		stopCancellation := providerUtils.SetupStreamCancellation(ctx, resp.BodyStream(), provider.logger)
		defer stopCancellation()

		lastChunkTime := startTime
		chunkIndex := 0

		// Setup SSE event reader for event+data format
		sseReader := providerUtils.GetSSEEventReader(ctx, reader)

		messageID := prediction.ID

		for {
			// Check for context cancellation
			select {
			case <-ctx.Done():
				return
			default:
			}

			eventType, eventDataBytes, readErr := sseReader.ReadEvent()
			if readErr != nil {
				// If context was cancelled/timed out, let defer handle it
				if ctx.Err() != nil {
					return
				}
				if readErr != io.EOF {
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					provider.logger.Warn("Error reading stream: %v", readErr)
					enrichedErr := providerUtils.EnrichError(ctx, providerUtils.NewGatewayOperationError(schemas.ErrProviderDoRequest, readErr), jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, enrichedErr, responseChan, provider.logger, postHookSpanFinalizer)
				}
				break
			}

			eventData := string(eventDataBytes)
			if eventType == "" && eventData == "" {
				continue
			}

			// Process the complete event
			switch eventType {
			case "output":
				// Accumulate content from data field
				if eventData != "" {
					// Create a streaming chunk with text completion response
					text := eventData
					response := &schemas.GatewayTextCompletionResponse{
						ID:     messageID,
						Model:  request.Model,
						Object: "text_completion",
						Choices: []schemas.GatewayResponseChoice{
							{
								Index: 0,
								TextCompletionResponseChoice: &schemas.TextCompletionResponseChoice{
									Text: &text,
								},
							},
						},
						ExtraFields: schemas.GatewayResponseExtraFields{
							ChunkIndex: chunkIndex,
							Latency:    time.Since(lastChunkTime).Milliseconds(),
						},
					}

					// Set raw response if enabled (per-chunk event as JSON string)
					if providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse) {
						rawEvent := ReplicateSSEEvent{Event: eventType, Data: eventData}
						if eventJSON, err := providerUtils.MarshalSorted(rawEvent); err == nil {
							response.ExtraFields.RawResponse = string(eventJSON)
						}
					}

					lastChunkTime = time.Now()
					chunkIndex++

					providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
						providerUtils.GetGatewayResponseForStreamResponse(response, nil, nil, nil, nil, nil),
						responseChan, postHookSpanFinalizer)
				}

			case "done":
				// Parse done event data
				var doneData ReplicateDoneEvent
				if eventData != "" && eventData != "{}" {
					if err := sonic.Unmarshal(eventDataBytes, &doneData); err != nil {
						provider.logger.Warn(fmt.Sprintf("Failed to parse done event data: %v", err))
					}
				}

				// Check for cancellation or error
				switch doneData.Reason {
				case "canceled":
					gatewayErr := providerUtils.NewGatewayOperationError(
						"prediction was canceled",
						fmt.Errorf("stream ended: prediction canceled"))
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					enrichedErr := providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, enrichedErr, responseChan, provider.logger, postHookSpanFinalizer)
					// Explicitly close the body stream to terminate connection to Replicate
					resp.CloseBodyStream()
					return

				case "error":
					errorMsg := "prediction failed"
					if doneData.Output != nil {
						errorMsg = fmt.Sprintf("prediction failed: %v", doneData.Output)
					}
					gatewayErr := providerUtils.NewGatewayOperationError(
						errorMsg,
						fmt.Errorf("stream ended with error"))
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					enrichedErr := providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, enrichedErr, responseChan, provider.logger, postHookSpanFinalizer)
					// Explicitly close the body stream to terminate connection to Replicate
					resp.CloseBodyStream()
					return
				}

				// Send final chunk with finish reason
				finishReason := schemas.Ptr("stop")
				finalResponse := providerUtils.CreateGatewayTextCompletionChunkResponse(
					messageID,
					nil, // usage - not available in done event
					finishReason,
					chunkIndex,
					schemas.TextCompletionStreamRequest,
					request.Model)

				// Set raw request if enabled
				if providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest) {
					providerUtils.ParseAndSetRawRequest(&finalResponse.ExtraFields, jsonData)
				}

				finalResponse.ExtraFields.Latency = time.Since(startTime).Milliseconds()

				ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
				providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
					providerUtils.GetGatewayResponseForStreamResponse(finalResponse, nil, nil, nil, nil, nil),
					responseChan, postHookSpanFinalizer)
				resp.CloseBodyStream()
				return
			}
		}
	}()

	return responseChan, nil
}

// ChatCompletion performs a chat completion request to the replicate API.
func (provider *ReplicateProvider) ChatCompletion(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayChatRequest) (*schemas.GatewayChatResponse, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.ChatCompletionRequest); err != nil {
		return nil, err
	}

	// build replicate request
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) { return ToReplicateChatRequest(request) })
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Check for Prefer: wait header from context for sync mode
	isSync := parsePreferHeader(provider.networkConfig.ExtraHeaders)

	// Build prediction URL based on model type (version ID or model name)
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.ChatCompletionRequest,
		useDeploymentsEndpoint(ctx, key),
	)

	// create prediction
	prediction, rawResponse, latency, providerResponseHeaders, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		false,
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// if not sync, poll until done
	if !isSync && !isTerminalStatus(prediction.Status) {
		prediction, rawResponse, providerResponseHeaders, err = pollPrediction(
			ctx,
			provider.client,
			prediction.URLs.Get,
			key,
			provider.networkConfig.DefaultRequestTimeoutInSeconds,
			provider.logger,
			providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse),
		)
		if err != nil {
			return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
		}
	}

	// Check for terminal error status (failed/canceled) after sync mode or polling
	if err := checkForErrorStatus(prediction); err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	if providerResponseHeaders != nil {
		ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)
	}

	// Convert to Gateway response
	gatewayResponse := prediction.ToGatewayChatResponse()

	// Set extra fields
	gatewayResponse.ExtraFields.Latency = latency.Milliseconds()
	gatewayResponse.ExtraFields.ProviderResponseHeaders = providerResponseHeaders
	if providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest) {
		providerUtils.ParseAndSetRawRequest(&gatewayResponse.ExtraFields, jsonData)
	}
	if providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse) {
		gatewayResponse.ExtraFields.RawResponse = rawResponse
	}

	return gatewayResponse, nil
}

// ChatCompletionStream performs a streaming chat completion request to the replicate API.
// It supports real-time streaming of responses using Server-Sent Events (SSE).
// Returns a channel containing GatewayResponse objects representing the stream or an error if the request fails.
func (provider *ReplicateProvider) ChatCompletionStream(ctx *schemas.GatewayContext, postHookRunner schemas.PostHookRunner, postHookSpanFinalizer func(context.Context), key schemas.Key, request *schemas.GatewayChatRequest) (chan *schemas.GatewayStreamChunk, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.ChatCompletionStreamRequest); err != nil {
		return nil, err
	}

	// Convert Gateway request to Replicate format with streaming enabled
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) {
			replicateReq, err := ToReplicateChatRequest(request)
			if err != nil {
				return nil, err
			}
			replicateReq.Stream = schemas.Ptr(true)
			return replicateReq, nil
		})
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Build prediction URL based on model type (version ID or model name)
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.ChatCompletionStreamRequest,
		useDeploymentsEndpoint(ctx, key),
	)

	startTime := time.Now()
	// Create prediction
	prediction, _, latency, _, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		true,
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Verify stream URL is available
	if prediction.URLs == nil || prediction.URLs.Stream == nil || *prediction.URLs.Stream == "" {
		gatewayErr := providerUtils.NewGatewayOperationError(
			"stream URL not available in prediction response",
			fmt.Errorf("prediction response missing stream URL"))
		return nil, providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	streamURL := *prediction.URLs.Stream

	// Connect to stream URL
	_, resp, gatewayErr := listenToReplicateStreamURL(ctx, provider.streamingClient, streamURL, key)
	if gatewayErr != nil {
		return nil, providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Store provider response headers in context for transport layer
	ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerUtils.ExtractProviderResponseHeaders(resp))

	// Large payload streaming passthrough — pipe raw upstream SSE to client
	if providerUtils.SetupStreamingPassthrough(ctx, resp) {
		responseChan := make(chan *schemas.GatewayStreamChunk)
		providerUtils.CloseStream(ctx, responseChan)
		return responseChan, nil
	}

	// Create response channel
	responseChan := make(chan *schemas.GatewayStreamChunk, schemas.DefaultStreamBufferSize)

	providerUtils.SetStreamIdleTimeoutIfEmpty(ctx, provider.networkConfig.StreamIdleTimeoutInSeconds)

	// Start streaming in a goroutine
	go func() {
		defer providerUtils.EnsureStreamFinalizerCalled(ctx, postHookSpanFinalizer)
		defer func() {
			if ctx.Err() == context.Canceled {
				providerUtils.HandleStreamCancellation(ctx, postHookRunner, responseChan, provider.logger, postHookSpanFinalizer, jsonData)
			} else if ctx.Err() == context.DeadlineExceeded {
				providerUtils.HandleStreamTimeout(ctx, postHookRunner, responseChan, provider.logger, postHookSpanFinalizer, jsonData)
			}
			providerUtils.CloseStream(ctx, responseChan)
		}()
		defer providerUtils.ReleaseStreamingResponse(ctx, resp)

		// Decompress gzip-encoded streams transparently (no-op for non-gzip)
		reader, releaseGzip := providerUtils.DecompressStreamBody(resp)
		defer releaseGzip()

		// Wrap reader with idle timeout to detect stalled streams.
		reader, stopIdleTimeout := providerUtils.NewIdleTimeoutReader(reader, resp.BodyStream(), providerUtils.GetStreamIdleTimeout(ctx), ctx)
		defer stopIdleTimeout()

		// Setup cancellation handler to close the raw network stream on ctx cancellation,
		// which immediately unblocks any in-progress read (including reads blocked inside a gzip decompression layer).
		stopCancellation := providerUtils.SetupStreamCancellation(ctx, resp.BodyStream(), provider.logger)
		defer stopCancellation()

		lastChunkTime := startTime
		chunkIndex := 0

		// Setup SSE event reader for event+data format
		sseReader := providerUtils.GetSSEEventReader(ctx, reader)

		messageID := prediction.ID

		for {
			// Check for context cancellation
			select {
			case <-ctx.Done():
				return
			default:
			}

			eventType, eventDataBytes, readErr := sseReader.ReadEvent()
			if readErr != nil {
				// If context was cancelled/timed out, let defer handle it
				if ctx.Err() != nil {
					return
				}
				if readErr != io.EOF {
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					provider.logger.Warn("Error reading stream: %v", readErr)
					enrichedErr := providerUtils.EnrichError(ctx, providerUtils.NewGatewayOperationError(schemas.ErrProviderDoRequest, readErr), jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, enrichedErr, responseChan, provider.logger, postHookSpanFinalizer)
				}
				break
			}

			eventData := string(eventDataBytes)
			if eventType == "" && eventData == "" {
				continue
			}

			// Process the complete event
			switch eventType {
			case "output":
				// Accumulate content from data field
				if eventData != "" {
					// Create a streaming chunk
					content := eventData
					role := string(schemas.ChatMessageRoleAssistant)
					delta := &schemas.ChatStreamResponseChoiceDelta{
						Content: &content,
						Role:    &role,
					}

					response := &schemas.GatewayChatResponse{
						ID:      messageID,
						Model:   request.Model,
						Object:  "chat.completion.chunk",
						Created: int(time.Now().Unix()),
						Choices: []schemas.GatewayResponseChoice{
							{
								Index: 0,
								ChatStreamResponseChoice: &schemas.ChatStreamResponseChoice{
									Delta: delta,
								},
							},
						},
						ExtraFields: schemas.GatewayResponseExtraFields{
							ChunkIndex: chunkIndex,
							Latency:    time.Since(lastChunkTime).Milliseconds(),
						},
					}

					// Set raw response if enabled (per-chunk event as JSON string)
					if providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse) {
						rawEvent := ReplicateSSEEvent{Event: eventType, Data: eventData}
						if eventJSON, err := providerUtils.MarshalSorted(rawEvent); err == nil {
							response.ExtraFields.RawResponse = string(eventJSON)
						}
					}

					lastChunkTime = time.Now()
					chunkIndex++

					providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
						providerUtils.GetGatewayResponseForStreamResponse(nil, response, nil, nil, nil, nil),
						responseChan, postHookSpanFinalizer)
				}

			case "done":
				// Parse done event data
				var doneData ReplicateDoneEvent
				if eventData != "" && eventData != "{}" {
					if err := sonic.Unmarshal(eventDataBytes, &doneData); err != nil {
						provider.logger.Warn(fmt.Sprintf("Failed to parse done event data: %v", err))
					}
				}

				// Check for cancellation or error
				switch doneData.Reason {
				case "canceled":
					gatewayErr := providerUtils.NewGatewayOperationError(
						"prediction was canceled",
						fmt.Errorf("stream ended: prediction canceled"))
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					enrichedErr := providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, enrichedErr, responseChan, provider.logger, postHookSpanFinalizer)
					// Explicitly close the body stream to terminate connection to Replicate
					resp.CloseBodyStream()
					return

				case "error":
					errorMsg := "prediction failed"
					if doneData.Output != nil {
						errorMsg = fmt.Sprintf("prediction failed: %v", doneData.Output)
					}
					gatewayErr := providerUtils.NewGatewayOperationError(
						errorMsg,
						fmt.Errorf("stream ended with error"))
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					enrichedErr := providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, enrichedErr, responseChan, provider.logger, postHookSpanFinalizer)
					// Explicitly close the body stream to terminate connection to Replicate
					resp.CloseBodyStream()
					return
				}

				// Send final chunk with finish reason
				finishReason := "stop"
				finalResponse := &schemas.GatewayChatResponse{
					ID:      messageID,
					Model:   request.Model,
					Object:  "chat.completion.chunk",
					Created: int(time.Now().Unix()),
					Choices: []schemas.GatewayResponseChoice{
						{
							Index:        0,
							FinishReason: &finishReason,
							ChatStreamResponseChoice: &schemas.ChatStreamResponseChoice{
								Delta: &schemas.ChatStreamResponseChoiceDelta{},
							},
						},
					},
					ExtraFields: schemas.GatewayResponseExtraFields{
						ChunkIndex: chunkIndex,
						Latency:    time.Since(startTime).Milliseconds(),
					},
				}

				// Set raw request if enabled
				if providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest) {
					providerUtils.ParseAndSetRawRequest(&finalResponse.ExtraFields, jsonData)
				}

				ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
				providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
					providerUtils.GetGatewayResponseForStreamResponse(nil, finalResponse, nil, nil, nil, nil),
					responseChan, postHookSpanFinalizer)
				resp.CloseBodyStream()
				return
			}
		}
	}()

	return responseChan, nil
}

// Responses performs a responses request to the replicate API.
func (provider *ReplicateProvider) Responses(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayResponsesRequest) (*schemas.GatewayResponsesResponse, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.ResponsesRequest); err != nil {
		return nil, err
	}

	// build replicate request
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) { return ToReplicateResponsesRequest(request) })
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Check for Prefer: wait header from context for sync mode
	isSync := parsePreferHeader(provider.networkConfig.ExtraHeaders)

	// Build prediction URL based on model type (version ID or model name)
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.ResponsesRequest,
		useDeploymentsEndpoint(ctx, key),
	)

	// create prediction
	prediction, rawResponse, latency, providerResponseHeaders, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		false,
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// if not sync, poll until done
	if !isSync && !isTerminalStatus(prediction.Status) {
		prediction, rawResponse, providerResponseHeaders, err = pollPrediction(
			ctx,
			provider.client,
			prediction.URLs.Get,
			key,
			provider.networkConfig.DefaultRequestTimeoutInSeconds,
			provider.logger,
			providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse),
		)
		if err != nil {
			return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
		}
	}

	// Check for terminal error status (failed/canceled) after sync mode or polling
	if err := checkForErrorStatus(prediction); err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	if providerResponseHeaders != nil {
		ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)
	}

	// Convert to Gateway response
	response := prediction.ToGatewayResponsesResponse()
	response.ExtraFields.Latency = latency.Milliseconds()
	response.ExtraFields.ProviderResponseHeaders = providerResponseHeaders
	if providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest) {
		providerUtils.ParseAndSetRawRequest(&response.ExtraFields, jsonData)
	}
	if providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse) {
		response.ExtraFields.RawResponse = rawResponse
	}
	return response, nil
}

// ResponsesStream performs a streaming responses request to the replicate API.
func (provider *ReplicateProvider) ResponsesStream(ctx *schemas.GatewayContext, postHookRunner schemas.PostHookRunner, postHookSpanFinalizer func(context.Context), key schemas.Key, request *schemas.GatewayResponsesRequest) (chan *schemas.GatewayStreamChunk, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.ResponsesStreamRequest); err != nil {
		return nil, err
	}

	// Build replicate request
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) { return ToReplicateResponsesRequest(request) })
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Enable streaming (using sjson to set field directly, preserving key order)
	if updatedData, err := providerUtils.SetJSONField(jsonData, "stream", true); err != nil {
		return nil, providerUtils.NewGatewayOperationError("failed to set stream field", err)
	} else {
		jsonData = updatedData
	}

	// Build prediction URL
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.ResponsesStreamRequest,
		useDeploymentsEndpoint(ctx, key),
	)

	startTime := time.Now()
	// Create prediction
	prediction, _, latency, _, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		true, // Streaming request, strip Prefer header for async mode
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Verify stream URL is available
	if prediction.URLs == nil || prediction.URLs.Stream == nil || *prediction.URLs.Stream == "" {
		gatewayErr := providerUtils.NewGatewayOperationError(
			"stream URL not available in prediction response",
			fmt.Errorf("prediction response missing stream URL"))
		return nil, providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	streamURL := *prediction.URLs.Stream

	// Setup request for streaming
	req := fasthttp.AcquireRequest()
	resp := fasthttp.AcquireResponse()
	resp.StreamBody = true
	defer fasthttp.ReleaseRequest(req)

	req.Header.SetMethod(http.MethodGet)
	req.SetRequestURI(streamURL)
	req.Header.Set("Accept", "text/event-stream")

	// Set authorization
	if key.Value.GetValue() != "" {
		req.Header.Set("Authorization", "Bearer "+key.Value.GetValue())
	}

	// Set extra headers
	providerUtils.SetExtraHeaders(ctx, req, provider.networkConfig.ExtraHeaders, nil)

	// Make the streaming request
	startTime = time.Now()
	streamErr := provider.streamingClient.Do(req, resp)
	latency = time.Since(startTime)
	if streamErr != nil {
		defer providerUtils.ReleaseStreamingResponse(ctx, resp)
		if errors.Is(streamErr, context.Canceled) {
			return nil, providerUtils.EnrichError(ctx, &schemas.GatewayError{
				IsGatewayError: false,
				Error: &schemas.ErrorField{
					Type:    schemas.Ptr(schemas.RequestCancelled),
					Message: schemas.ErrRequestCancelled,
					Error:   streamErr,
				},
			}, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
		}
		if errors.Is(streamErr, fasthttp.ErrTimeout) || errors.Is(streamErr, context.DeadlineExceeded) {
			return nil, providerUtils.EnrichError(ctx, providerUtils.NewGatewayTimeoutError(schemas.ErrProviderRequestTimedOut, streamErr), jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
		}
		return nil, providerUtils.EnrichError(ctx, providerUtils.NewGatewayOperationError(schemas.ErrProviderDoRequest, streamErr), jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Extract provider response headers before status check so error responses also forward them
	ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerUtils.ExtractProviderResponseHeaders(resp))

	// Check for HTTP errors
	if resp.StatusCode() != fasthttp.StatusOK {
		defer providerUtils.ReleaseStreamingResponse(ctx, resp)
		body := resp.Body()
		return nil, providerUtils.EnrichError(ctx, parseReplicateError(body, resp.StatusCode()), jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Large payload streaming passthrough — pipe raw upstream SSE to client
	if providerUtils.SetupStreamingPassthrough(ctx, resp) {
		responseChan := make(chan *schemas.GatewayStreamChunk)
		providerUtils.CloseStream(ctx, responseChan)
		return responseChan, nil
	}

	// Create response channel
	responseChan := make(chan *schemas.GatewayStreamChunk, schemas.DefaultStreamBufferSize)

	providerUtils.SetStreamIdleTimeoutIfEmpty(ctx, provider.networkConfig.StreamIdleTimeoutInSeconds)

	// Start streaming in a goroutine
	go func() {
		// Registered first so the post-hook span finalizer runs on every exit
		// path — including the empty-reader early return below, which would
		// otherwise skip any finalizer declared later in this goroutine.
		defer providerUtils.EnsureStreamFinalizerCalled(ctx, postHookSpanFinalizer)
		defer func() {
			if ctx.Err() == context.Canceled {
				providerUtils.HandleStreamCancellation(ctx, postHookRunner, responseChan, provider.logger, postHookSpanFinalizer, jsonData)
			} else if ctx.Err() == context.DeadlineExceeded {
				providerUtils.HandleStreamTimeout(ctx, postHookRunner, responseChan, provider.logger, postHookSpanFinalizer, jsonData)
			}
			providerUtils.CloseStream(ctx, responseChan)
		}()
		defer providerUtils.ReleaseStreamingResponse(ctx, resp)

		// Decompress gzip-encoded streams transparently (no-op for non-gzip)
		reader, releaseGzip := providerUtils.DecompressStreamBody(resp)
		defer releaseGzip()

		if reader == nil {
			gatewayErr := providerUtils.NewGatewayOperationError(
				"provider returned an empty response",
				fmt.Errorf("provider returned an empty response"))
			ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
			providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency), responseChan, provider.logger, postHookSpanFinalizer)
			return
		}

		// Wrap reader with idle timeout to detect stalled streams.
		reader, stopIdleTimeout := providerUtils.NewIdleTimeoutReader(reader, resp.BodyStream(), providerUtils.GetStreamIdleTimeout(ctx), ctx)
		defer stopIdleTimeout()

		// Setup cancellation handler to close the raw network stream on ctx cancellation,
		// which immediately unblocks any in-progress read (including reads blocked inside a gzip decompression layer).
		stopCancellation := providerUtils.SetupStreamCancellation(ctx, resp.BodyStream(), provider.logger)
		defer stopCancellation()

		sseReader := providerUtils.GetSSEEventReader(ctx, reader)
		sequenceNumber := 0
		messageID := prediction.ID
		// Generate a unique item ID for the message (needed for accumulator to track deltas)
		itemID := "msg_" + messageID

		// Track lifecycle state
		var hasEmittedCreated, hasEmittedInProgress bool
		var hasEmittedOutputItemAdded, hasEmittedContentPartAdded bool
		var hasReceivedContent bool
		outputIndex := 0
		contentIndex := 0

		// Accumulate raw responses for debugging
		var rawResponseChunks []interface{}
		sendBackRawRequest := providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest)
		sendBackRawResponse := providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse)

		for {
			if ctx.Err() != nil {
				return
			}

			eventType, eventDataBytes, readErr := sseReader.ReadEvent()
			if readErr != nil {
				if ctx.Err() != nil {
					return
				}
				if readErr != io.EOF {
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					provider.logger.Warn("Error reading stream: %v", readErr)
					gatewayErr := providerUtils.NewGatewayOperationError(schemas.ErrProviderDoRequest, readErr)

					// Include accumulated raw responses in error
					if sendBackRawResponse && len(rawResponseChunks) > 0 {
						gatewayErr.ExtraFields.RawResponse = rawResponseChunks
					}

					enrichedErr := providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, sendBackRawRequest, sendBackRawResponse, latency)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, enrichedErr, responseChan, provider.logger, postHookSpanFinalizer)
					return
				}
				break
			}

			currentEvent := ReplicateSSEEvent{
				Event: eventType,
				Data:  string(eventDataBytes),
			}

			if currentEvent.Event != "" {
				// Process the event
				switch currentEvent.Event {
				case "output":
					// Text chunk received
					if currentEvent.Data != "" {
						// Accumulate raw response if enabled
						if sendBackRawResponse {
							rawResponseChunks = append(rawResponseChunks, currentEvent)
						}

						// Emit lifecycle events on first content
						if !hasEmittedCreated {
							// response.created
							createdResp := &schemas.GatewayResponsesStreamResponse{
								Type:           schemas.ResponsesStreamResponseTypeCreated,
								SequenceNumber: sequenceNumber,
								Response: &schemas.GatewayResponsesResponse{
									ID:        schemas.Ptr(messageID),
									Model:     request.Model,
									CreatedAt: int(startTime.Unix()),
								},
								ExtraFields: schemas.GatewayResponseExtraFields{
									Latency:    time.Since(startTime).Milliseconds(),
									ChunkIndex: sequenceNumber,
								},
							}
							if sendBackRawRequest {
								providerUtils.ParseAndSetRawRequest(&createdResp.ExtraFields, jsonData)
							}
							providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
								providerUtils.GetGatewayResponseForStreamResponse(nil, nil, createdResp, nil, nil, nil),
								responseChan, postHookSpanFinalizer)
							sequenceNumber++
							hasEmittedCreated = true
						}

						if !hasEmittedInProgress {
							// response.in_progress
							inProgressResp := &schemas.GatewayResponsesStreamResponse{
								Type:           schemas.ResponsesStreamResponseTypeInProgress,
								SequenceNumber: sequenceNumber,
								Response: &schemas.GatewayResponsesResponse{
									ID:        schemas.Ptr(messageID),
									CreatedAt: int(startTime.Unix()),
								},
								ExtraFields: schemas.GatewayResponseExtraFields{
									ChunkIndex: sequenceNumber,
								},
							}
							providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
								providerUtils.GetGatewayResponseForStreamResponse(nil, nil, inProgressResp, nil, nil, nil),
								responseChan, postHookSpanFinalizer)
							sequenceNumber++
							hasEmittedInProgress = true
						}

						if !hasEmittedOutputItemAdded {
							// response.output_item.added
							messageType := schemas.ResponsesMessageTypeMessage
							role := schemas.ResponsesInputMessageRoleAssistant
							status := "in_progress"
							itemAddedResp := &schemas.GatewayResponsesStreamResponse{
								Type:           schemas.ResponsesStreamResponseTypeOutputItemAdded,
								SequenceNumber: sequenceNumber,
								OutputIndex:    schemas.Ptr(outputIndex),
								Item: &schemas.ResponsesMessage{
									ID:     schemas.Ptr(itemID),
									Type:   &messageType,
									Role:   &role,
									Status: &status,
									Content: &schemas.ResponsesMessageContent{
										ContentBlocks: []schemas.ResponsesMessageContentBlock{},
									},
								},
								ExtraFields: schemas.GatewayResponseExtraFields{
									ChunkIndex: sequenceNumber,
								},
							}
							providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
								providerUtils.GetGatewayResponseForStreamResponse(nil, nil, itemAddedResp, nil, nil, nil),
								responseChan, postHookSpanFinalizer)
							sequenceNumber++
							hasEmittedOutputItemAdded = true
						}

						if !hasEmittedContentPartAdded {
							// response.content_part.added
							emptyText := ""
							partAddedResp := &schemas.GatewayResponsesStreamResponse{
								Type:           schemas.ResponsesStreamResponseTypeContentPartAdded,
								SequenceNumber: sequenceNumber,
								OutputIndex:    schemas.Ptr(outputIndex),
								ContentIndex:   schemas.Ptr(contentIndex),
								ItemID:         schemas.Ptr(itemID),
								Part: &schemas.ResponsesMessageContentBlock{
									Type: schemas.ResponsesOutputMessageContentTypeText,
									Text: &emptyText,
									ResponsesOutputMessageContentText: &schemas.ResponsesOutputMessageContentText{
										Annotations: []schemas.ResponsesOutputMessageContentTextAnnotation{},
										LogProbs:    []schemas.ResponsesOutputMessageContentTextLogProb{},
									},
								},
								ExtraFields: schemas.GatewayResponseExtraFields{
									ChunkIndex: sequenceNumber,
								},
							}
							providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
								providerUtils.GetGatewayResponseForStreamResponse(nil, nil, partAddedResp, nil, nil, nil),
								responseChan, postHookSpanFinalizer)
							sequenceNumber++
							hasEmittedContentPartAdded = true
						}

						// response.output_text.delta
						deltaResp := &schemas.GatewayResponsesStreamResponse{
							Type:           schemas.ResponsesStreamResponseTypeOutputTextDelta,
							SequenceNumber: sequenceNumber,
							OutputIndex:    schemas.Ptr(outputIndex),
							ContentIndex:   schemas.Ptr(contentIndex),
							ItemID:         schemas.Ptr(itemID),
							Delta:          schemas.Ptr(currentEvent.Data),
							LogProbs:       []schemas.ResponsesOutputMessageContentTextLogProb{},
							ExtraFields: schemas.GatewayResponseExtraFields{
								ChunkIndex: sequenceNumber,
							},
						}
						providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
							providerUtils.GetGatewayResponseForStreamResponse(nil, nil, deltaResp, nil, nil, nil),
							responseChan, postHookSpanFinalizer)
						sequenceNumber++
						hasReceivedContent = true
					}
				case "done":
					// Accumulate done event in raw responses if enabled
					if sendBackRawResponse {
						rawResponseChunks = append(rawResponseChunks, currentEvent)
					}

					// Stream completed
					if hasReceivedContent {
						// response.output_text.done
						textDoneResp := &schemas.GatewayResponsesStreamResponse{
							Type:           schemas.ResponsesStreamResponseTypeOutputTextDone,
							SequenceNumber: sequenceNumber,
							OutputIndex:    schemas.Ptr(outputIndex),
							ContentIndex:   schemas.Ptr(contentIndex),
							ItemID:         schemas.Ptr(itemID),
							LogProbs:       []schemas.ResponsesOutputMessageContentTextLogProb{},
							ExtraFields: schemas.GatewayResponseExtraFields{
								ChunkIndex: sequenceNumber,
							},
						}
						providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
							providerUtils.GetGatewayResponseForStreamResponse(nil, nil, textDoneResp, nil, nil, nil),
							responseChan, postHookSpanFinalizer)
						sequenceNumber++

						// response.content_part.done
						partDoneResp := &schemas.GatewayResponsesStreamResponse{
							Type:           schemas.ResponsesStreamResponseTypeContentPartDone,
							SequenceNumber: sequenceNumber,
							OutputIndex:    schemas.Ptr(outputIndex),
							ContentIndex:   schemas.Ptr(contentIndex),
							ItemID:         schemas.Ptr(itemID),
							Part: &schemas.ResponsesMessageContentBlock{
								Type: schemas.ResponsesOutputMessageContentTypeText,
								ResponsesOutputMessageContentText: &schemas.ResponsesOutputMessageContentText{
									Annotations: []schemas.ResponsesOutputMessageContentTextAnnotation{},
									LogProbs:    []schemas.ResponsesOutputMessageContentTextLogProb{},
								},
							},
							ExtraFields: schemas.GatewayResponseExtraFields{
								ChunkIndex: sequenceNumber,
							},
						}
						providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
							providerUtils.GetGatewayResponseForStreamResponse(nil, nil, partDoneResp, nil, nil, nil),
							responseChan, postHookSpanFinalizer)
						sequenceNumber++

						// response.output_item.done
						messageType := schemas.ResponsesMessageTypeMessage
						role := schemas.ResponsesInputMessageRoleAssistant
						status := "completed"
						itemDoneResp := &schemas.GatewayResponsesStreamResponse{
							Type:           schemas.ResponsesStreamResponseTypeOutputItemDone,
							SequenceNumber: sequenceNumber,
							OutputIndex:    schemas.Ptr(outputIndex),
							Item: &schemas.ResponsesMessage{
								ID:     schemas.Ptr(itemID),
								Type:   &messageType,
								Role:   &role,
								Status: &status,
								Content: &schemas.ResponsesMessageContent{
									ContentBlocks: []schemas.ResponsesMessageContentBlock{
										{
											Type: schemas.ResponsesOutputMessageContentTypeText,
											ResponsesOutputMessageContentText: &schemas.ResponsesOutputMessageContentText{
												Annotations: []schemas.ResponsesOutputMessageContentTextAnnotation{},
												LogProbs:    []schemas.ResponsesOutputMessageContentTextLogProb{},
											},
										},
									},
								},
							},
							ExtraFields: schemas.GatewayResponseExtraFields{
								ChunkIndex: sequenceNumber,
							},
						}
						providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
							providerUtils.GetGatewayResponseForStreamResponse(nil, nil, itemDoneResp, nil, nil, nil),
							responseChan, postHookSpanFinalizer)
						sequenceNumber++
					}

					// response.completed
					completedResp := &schemas.GatewayResponsesStreamResponse{
						Type:           schemas.ResponsesStreamResponseTypeCompleted,
						SequenceNumber: sequenceNumber,
						Response: &schemas.GatewayResponsesResponse{
							ID:          schemas.Ptr(messageID),
							Model:       request.Model,
							CreatedAt:   int(startTime.Unix()),
							CompletedAt: schemas.Ptr(int(time.Now().Unix())),
						},
						ExtraFields: schemas.GatewayResponseExtraFields{
							Latency:    time.Since(startTime).Milliseconds(),
							ChunkIndex: sequenceNumber,
						},
					}

					// Set raw request if enabled (on final chunk only)
					if sendBackRawRequest {
						providerUtils.ParseAndSetRawRequest(&completedResp.ExtraFields, jsonData)
					}

					// Set raw response if enabled
					if sendBackRawResponse && len(rawResponseChunks) > 0 {
						completedResp.ExtraFields.RawResponse = rawResponseChunks
					}

					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
						providerUtils.GetGatewayResponseForStreamResponse(nil, nil, completedResp, nil, nil, nil),
						responseChan, postHookSpanFinalizer)
					resp.CloseBodyStream()
					return
				case "error":
					// Accumulate error event in raw responses if enabled
					if sendBackRawResponse {
						rawResponseChunks = append(rawResponseChunks, currentEvent)
					}

					// Handle error
					errorMsg := "stream error"
					if currentEvent.Data != "" {
						errorMsg = currentEvent.Data
					}
					gatewayErr := providerUtils.NewGatewayOperationError(
						errorMsg,
						fmt.Errorf("stream error: %s", errorMsg))

					// Include accumulated raw responses in error
					if sendBackRawResponse && len(rawResponseChunks) > 0 {
						gatewayErr.ExtraFields.RawResponse = rawResponseChunks
					}

					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					enrichedErr := providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, sendBackRawRequest, sendBackRawResponse, latency)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, enrichedErr, responseChan, provider.logger, postHookSpanFinalizer)
					resp.CloseBodyStream()
					return
				}
			}
		}
	}()

	return responseChan, nil
}

// Embedding is not supported by the replicate provider.
func (provider *ReplicateProvider) Embedding(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayEmbeddingRequest) (*schemas.GatewayEmbeddingResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.EmbeddingRequest, provider.GetProviderKey())
}

// Speech is not supported by the replicate provider.
func (provider *ReplicateProvider) Speech(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewaySpeechRequest) (*schemas.GatewaySpeechResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.SpeechRequest, provider.GetProviderKey())
}

// Rerank is not supported by the Replicate provider.
func (provider *ReplicateProvider) Rerank(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayRerankRequest) (*schemas.GatewayRerankResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.RerankRequest, provider.GetProviderKey())
}

// OCR is not supported by the Replicate provider.
func (provider *ReplicateProvider) OCR(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayOCRRequest) (*schemas.GatewayOCRResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.OCRRequest, provider.GetProviderKey())
}

// SpeechStream is not supported by the replicate provider.
func (provider *ReplicateProvider) SpeechStream(ctx *schemas.GatewayContext, postHookRunner schemas.PostHookRunner, postHookSpanFinalizer func(context.Context), key schemas.Key, request *schemas.GatewaySpeechRequest) (chan *schemas.GatewayStreamChunk, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.SpeechStreamRequest, provider.GetProviderKey())
}

// Transcription is not supported by the replicate provider.
func (provider *ReplicateProvider) Transcription(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayTranscriptionRequest) (*schemas.GatewayTranscriptionResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.TranscriptionRequest, provider.GetProviderKey())
}

// TranscriptionStream is not supported by the replicate provider.
func (provider *ReplicateProvider) TranscriptionStream(ctx *schemas.GatewayContext, postHookRunner schemas.PostHookRunner, postHookSpanFinalizer func(context.Context), key schemas.Key, request *schemas.GatewayTranscriptionRequest) (chan *schemas.GatewayStreamChunk, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.TranscriptionStreamRequest, provider.GetProviderKey())
}

// ImageGeneration performs an image generation request to the replicate API using predictions.
func (provider *ReplicateProvider) ImageGeneration(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayImageGenerationRequest) (*schemas.GatewayImageGenerationResponse, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.ImageGenerationRequest); err != nil {
		return nil, err
	}

	// Convert Gateway request to Replicate format
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) {
			return ToReplicateImageGenerationInput(request), nil
		})
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Check for Prefer: wait header from context for sync mode
	isSync := parsePreferHeader(provider.networkConfig.ExtraHeaders)

	// Build prediction URL based on model type (version ID or model name)
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.ImageGenerationRequest,
		useDeploymentsEndpoint(ctx, key),
	)

	// Create prediction with appropriate mode
	prediction, rawResponse, latency, providerResponseHeaders, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		false,
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// If async mode and not complete, poll until done
	if !isSync && !isTerminalStatus(prediction.Status) {
		prediction, rawResponse, providerResponseHeaders, err = pollPrediction(
			ctx,
			provider.client,
			prediction.URLs.Get,
			key,
			provider.networkConfig.DefaultRequestTimeoutInSeconds,
			provider.logger,
			providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse),
		)
		if err != nil {
			return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
		}
	}

	// Check for terminal error status (failed/canceled) after sync mode or polling
	if err := checkForErrorStatus(prediction); err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	if providerResponseHeaders != nil {
		ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)
	}

	// Convert to Gateway response
	gatewayResponse, err := ToGatewayImageGenerationResponse(prediction)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Set extra fields
	gatewayResponse.ExtraFields.Latency = latency.Milliseconds()
	gatewayResponse.ExtraFields.ProviderResponseHeaders = providerResponseHeaders
	if providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest) {
		providerUtils.ParseAndSetRawRequest(&gatewayResponse.ExtraFields, jsonData)
	}
	if providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse) {
		gatewayResponse.ExtraFields.RawResponse = rawResponse
	}

	return gatewayResponse, nil
}

// ImageGenerationStream performs a streaming image generation request to the replicate API.
// It creates a prediction with streaming enabled and listens to the stream URL for progressive updates.
func (provider *ReplicateProvider) ImageGenerationStream(ctx *schemas.GatewayContext, postHookRunner schemas.PostHookRunner, postHookSpanFinalizer func(context.Context), key schemas.Key, request *schemas.GatewayImageGenerationRequest) (chan *schemas.GatewayStreamChunk, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.ImageGenerationStreamRequest); err != nil {
		return nil, err
	}

	sendBackRawRequest := providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest)
	sendBackRawResponse := providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse)

	// Convert Gateway request to Replicate format with streaming enabled
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) {
			replicateReq := ToReplicateImageGenerationInput(request)
			replicateReq.Stream = schemas.Ptr(true)
			return replicateReq, nil
		})
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Build prediction URL based on model type (version ID or model name)
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.ImageGenerationStreamRequest,
		useDeploymentsEndpoint(ctx, key),
	)
	startTime := time.Now()
	// Create prediction
	prediction, _, latency, _, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		true, // Streaming request, strip Prefer header for async mode
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Verify stream URL is available
	if prediction.URLs == nil || prediction.URLs.Stream == nil || *prediction.URLs.Stream == "" {
		return nil, providerUtils.EnrichError(
			ctx,
			providerUtils.NewGatewayOperationError(
				"stream URL not available in prediction response",
				fmt.Errorf("prediction response missing stream URL"),
			),
			jsonData,
			nil,
			sendBackRawRequest,
			sendBackRawResponse,
			latency,
		)
	}

	streamURL := *prediction.URLs.Stream

	// Connect to stream URL
	_, resp, gatewayErr := listenToReplicateStreamURL(ctx, provider.streamingClient, streamURL, key)
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Store provider response headers in context for transport layer
	ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerUtils.ExtractProviderResponseHeaders(resp))

	// Large payload streaming passthrough — pipe raw upstream SSE to client
	if providerUtils.SetupStreamingPassthrough(ctx, resp) {
		responseChan := make(chan *schemas.GatewayStreamChunk)
		providerUtils.CloseStream(ctx, responseChan)
		return responseChan, nil
	}

	// Create response channel
	responseChan := make(chan *schemas.GatewayStreamChunk, schemas.DefaultStreamBufferSize)

	providerUtils.SetStreamIdleTimeoutIfEmpty(ctx, provider.networkConfig.StreamIdleTimeoutInSeconds)

	// Start streaming in a goroutine
	go func() {
		defer providerUtils.EnsureStreamFinalizerCalled(ctx, postHookSpanFinalizer)
		defer func() {
			if ctx.Err() == context.Canceled {
				providerUtils.HandleStreamCancellation(ctx, postHookRunner, responseChan, provider.logger, postHookSpanFinalizer, jsonData)
			} else if ctx.Err() == context.DeadlineExceeded {
				providerUtils.HandleStreamTimeout(ctx, postHookRunner, responseChan, provider.logger, postHookSpanFinalizer, jsonData)
			}
			providerUtils.CloseStream(ctx, responseChan)
		}()
		defer providerUtils.ReleaseStreamingResponse(ctx, resp)

		// Decompress gzip-encoded streams transparently (no-op for non-gzip)
		reader, releaseGzip := providerUtils.DecompressStreamBody(resp)
		defer releaseGzip()

		// Wrap reader with idle timeout to detect stalled streams.
		reader, stopIdleTimeout := providerUtils.NewIdleTimeoutReader(reader, resp.BodyStream(), providerUtils.GetStreamIdleTimeout(ctx), ctx)
		defer stopIdleTimeout()

		// Setup cancellation handler to close the raw network stream on ctx cancellation,
		// which immediately unblocks any in-progress read (including reads blocked inside a gzip decompression layer).
		stopCancellation := providerUtils.SetupStreamCancellation(ctx, resp.BodyStream(), provider.logger)
		defer stopCancellation()

		lastChunkTime := startTime
		chunkIndex := 0

		// Setup SSE event reader for event+data format
		sseReader := providerUtils.GetSSEEventReader(ctx, reader)

		// Track last image data for final chunk
		var lastB64Data string
		var lastOutputFormat string
		// Accumulate all raw response chunks for complete stream history
		var rawResponseChunks []interface{}

		for {
			select {
			case <-ctx.Done():
				return
			default:
			}

			eventType, eventDataBytes, readErr := sseReader.ReadEvent()
			if readErr != nil {
				if ctx.Err() != nil {
					return
				}
				if readErr != io.EOF {
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					provider.logger.Warn(fmt.Sprintf("Error reading SSE stream: %v", readErr))
					enrichedErr := providerUtils.EnrichError(ctx, providerUtils.NewGatewayOperationError(schemas.ErrProviderDoRequest, readErr), jsonData, nil, sendBackRawRequest, sendBackRawResponse, latency)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, enrichedErr, responseChan, provider.logger, postHookSpanFinalizer)
				}
				break
			}

			eventData := string(eventDataBytes)
			if eventType == "" && eventData == "" {
				continue
			}

			// Process the complete event
			switch eventType {
			case "output":
				// Check if data is a data URI (image) or plain text
				var b64Data, outputFormat string
				if strings.HasPrefix(eventData, "data:") {
					// Parse image data from data URI
					var mimeType string
					b64Data, mimeType = parseDataURIImage(eventData)

					// Extract output format from MIME type
					if mimeType != "" {
						// Convert "image/webp" to "webp"
						parts := strings.Split(mimeType, "/")
						if len(parts) == 2 {
							outputFormat = parts[1]
						}
					}
				} else {
					// For non-data-URI output (e.g., text), store as-is
					// This shouldn't happen for image generation but handle it gracefully
					provider.logger.Debug(fmt.Sprintf("Received non-data-URI output: %s", eventData[:min(100, len(eventData))]))
					// Skip non-image output for image generation
					continue
				}

				// Create chunk
				chunk := &schemas.GatewayImageGenerationStreamResponse{
					Type:         schemas.ImageGenerationEventTypePartial,
					Index:        0, // Single image for now
					ChunkIndex:   chunkIndex,
					B64JSON:      b64Data,
					CreatedAt:    time.Now().Unix(),
					OutputFormat: outputFormat,
					ExtraFields: schemas.GatewayResponseExtraFields{
						ChunkIndex: chunkIndex,
						Latency:    time.Since(lastChunkTime).Milliseconds(),
					},
				}

				// Accumulate raw response chunks if enabled
				if sendBackRawResponse {
					rawResponseChunks = append(rawResponseChunks, ReplicateSSEEvent{Event: eventType, Data: eventData})
				}

				// Track last image data for final chunk
				lastB64Data = b64Data
				lastOutputFormat = outputFormat

				lastChunkTime = time.Now()
				chunkIndex++

				providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
					providerUtils.GetGatewayResponseForStreamResponse(nil, nil, nil, nil, nil, chunk),
					responseChan, postHookSpanFinalizer)

			case "done":
				// Parse done event data
				var doneData ReplicateDoneEvent
				if eventData != "" && eventData != "{}" {
					if err := sonic.Unmarshal(eventDataBytes, &doneData); err != nil {
						provider.logger.Warn(fmt.Sprintf("Failed to parse done event data: %v", err))
					}
				}

				// Check for cancellation or error
				switch doneData.Reason {
				case "canceled":
					gatewayErr := providerUtils.NewGatewayOperationError(
						"prediction was canceled",
						fmt.Errorf("stream ended: prediction canceled"))
					// Include accumulated raw responses in error
					if sendBackRawResponse && len(rawResponseChunks) > 0 {
						gatewayErr.ExtraFields.RawResponse = rawResponseChunks
					}
					gatewayErr = providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, sendBackRawRequest, sendBackRawResponse, latency)
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, gatewayErr, responseChan, provider.logger, postHookSpanFinalizer)
					return
				case "error":
					gatewayErr := providerUtils.NewGatewayOperationError(
						"prediction failed",
						fmt.Errorf("stream ended with error"))
					// Include accumulated raw responses in error
					if sendBackRawResponse && len(rawResponseChunks) > 0 {
						gatewayErr.ExtraFields.RawResponse = rawResponseChunks
					}
					gatewayErr = providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, sendBackRawRequest, sendBackRawResponse, latency)
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, gatewayErr, responseChan, provider.logger, postHookSpanFinalizer)
					return
				}

				// Send completion chunk (success case when reason is empty or not present)
				finalChunk := &schemas.GatewayImageGenerationStreamResponse{
					Type:         schemas.ImageGenerationEventTypeCompleted,
					Index:        0,
					ChunkIndex:   chunkIndex,
					B64JSON:      lastB64Data,      // Include last image data
					OutputFormat: lastOutputFormat, // Include output format
					CreatedAt:    time.Now().Unix(),
					ExtraFields: schemas.GatewayResponseExtraFields{
						ChunkIndex: chunkIndex,
						Latency:    time.Since(startTime).Milliseconds(),
					},
				}

				// Set raw request only on final chunk if enabled
				if sendBackRawRequest {
					providerUtils.ParseAndSetRawRequest(&finalChunk.ExtraFields, jsonData)
				}

				// Set accumulated raw responses on final chunk if enabled
				if sendBackRawResponse {
					// Append the final done event to the accumulated chunks
					rawResponseChunks = append(rawResponseChunks, ReplicateSSEEvent{Event: eventType, Data: eventData})
					finalChunk.ExtraFields.RawResponse = rawResponseChunks
				}

				ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
				providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
					providerUtils.GetGatewayResponseForStreamResponse(nil, nil, nil, nil, nil, finalChunk),
					responseChan, postHookSpanFinalizer)
				return

			case "error":
				// Parse error event data
				var errorData ReplicateErrorEvent
				errorMsg := "stream error"

				if eventData != "" {
					if err := sonic.Unmarshal(eventDataBytes, &errorData); err != nil {
						provider.logger.Warn(fmt.Sprintf("Failed to parse error event data: %v", err))
						// Fallback to raw data
						errorMsg = eventData
					} else if errorData.Detail != "" {
						errorMsg = errorData.Detail
					}
				}

				gatewayErr := &schemas.GatewayError{
					IsGatewayError: false,
					Error: &schemas.ErrorField{
						Message: errorMsg,
					},
				}
				// Include accumulated raw responses in error
				if sendBackRawResponse {
					rawResponseChunks = append(rawResponseChunks, ReplicateSSEEvent{Event: eventType, Data: eventData})
					gatewayErr.ExtraFields.RawResponse = rawResponseChunks
				}
				gatewayErr = providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, sendBackRawRequest, sendBackRawResponse, latency)
				ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
				providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, gatewayErr, responseChan, provider.logger, postHookSpanFinalizer)
				return
			}
		}
	}()

	return responseChan, nil
}

// ImageEdit is not supported by the Replicate provider.
func (provider *ReplicateProvider) ImageEdit(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayImageEditRequest) (*schemas.GatewayImageGenerationResponse, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.ImageEditRequest); err != nil {
		return nil, err
	}

	// Convert Gateway request to Replicate format
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) {
			return ToReplicateImageEditInput(request), nil
		})
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Check for Prefer: wait header from context for sync mode
	isSync := parsePreferHeader(provider.networkConfig.ExtraHeaders)

	// Build prediction URL based on model type (version ID or model name)
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.ImageEditRequest,
		useDeploymentsEndpoint(ctx, key),
	)

	// Create prediction with appropriate mode
	prediction, rawResponse, latency, providerResponseHeaders, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		false,
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// If async mode and not complete, poll until done
	if !isSync && !isTerminalStatus(prediction.Status) {
		prediction, rawResponse, providerResponseHeaders, err = pollPrediction(
			ctx,
			provider.client,
			prediction.URLs.Get,
			key,
			provider.networkConfig.DefaultRequestTimeoutInSeconds,
			provider.logger,
			providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse),
		)
		if err != nil {
			return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
		}
	}

	// Check for terminal error status (failed/canceled) after sync mode or polling
	if err := checkForErrorStatus(prediction); err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	if providerResponseHeaders != nil {
		ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)
	}

	// Convert to Gateway response (reuse image generation response format)
	gatewayResponse, err := ToGatewayImageGenerationResponse(prediction)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Set extra fields
	gatewayResponse.ExtraFields.Latency = latency.Milliseconds()
	gatewayResponse.ExtraFields.ProviderResponseHeaders = providerResponseHeaders
	if providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest) {
		providerUtils.ParseAndSetRawRequest(&gatewayResponse.ExtraFields, jsonData)
	}
	if providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse) {
		gatewayResponse.ExtraFields.RawResponse = rawResponse
	}

	return gatewayResponse, nil
}

// ImageEditStream performs a streaming image edit request to the replicate API.
// It creates a prediction with streaming enabled and listens to the stream URL for progressive updates.
func (provider *ReplicateProvider) ImageEditStream(ctx *schemas.GatewayContext, postHookRunner schemas.PostHookRunner, postHookSpanFinalizer func(context.Context), key schemas.Key, request *schemas.GatewayImageEditRequest) (chan *schemas.GatewayStreamChunk, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.ImageEditStreamRequest); err != nil {
		return nil, err
	}

	sendBackRawRequest := providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest)
	sendBackRawResponse := providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse)

	// Convert Gateway request to Replicate format with streaming enabled
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) {
			replicateReq := ToReplicateImageEditInput(request)
			replicateReq.Stream = schemas.Ptr(true)
			return replicateReq, nil
		})
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Build prediction URL based on model type (version ID or model name)
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.ImageEditStreamRequest,
		useDeploymentsEndpoint(ctx, key),
	)

	startTime := time.Now()
	// Create prediction
	prediction, _, latency, _, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		true, // Streaming request, strip Prefer header for async mode
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	// Verify stream URL is available
	if prediction.URLs == nil || prediction.URLs.Stream == nil || *prediction.URLs.Stream == "" {
		return nil, providerUtils.EnrichError(
			ctx,
			providerUtils.NewGatewayOperationError(
				"stream URL not available in prediction response",
				fmt.Errorf("prediction response missing stream URL"),
			),
			jsonData,
			nil,
			sendBackRawRequest,
			sendBackRawResponse,
			latency,
		)
	}

	streamURL := *prediction.URLs.Stream

	// Connect to stream URL
	_, resp, gatewayErr := listenToReplicateStreamURL(ctx, provider.streamingClient, streamURL, key)
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Store provider response headers in context for transport layer
	ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerUtils.ExtractProviderResponseHeaders(resp))

	// Large payload streaming passthrough — pipe raw upstream SSE to client
	if providerUtils.SetupStreamingPassthrough(ctx, resp) {
		responseChan := make(chan *schemas.GatewayStreamChunk)
		providerUtils.CloseStream(ctx, responseChan)
		return responseChan, nil
	}

	// Create response channel
	responseChan := make(chan *schemas.GatewayStreamChunk, schemas.DefaultStreamBufferSize)

	providerUtils.SetStreamIdleTimeoutIfEmpty(ctx, provider.networkConfig.StreamIdleTimeoutInSeconds)

	// Start streaming in a goroutine
	go func() {
		defer providerUtils.EnsureStreamFinalizerCalled(ctx, postHookSpanFinalizer)
		defer func() {
			if ctx.Err() == context.Canceled {
				providerUtils.HandleStreamCancellation(ctx, postHookRunner, responseChan, provider.logger, postHookSpanFinalizer, jsonData)
			} else if ctx.Err() == context.DeadlineExceeded {
				providerUtils.HandleStreamTimeout(ctx, postHookRunner, responseChan, provider.logger, postHookSpanFinalizer, jsonData)
			}
			providerUtils.CloseStream(ctx, responseChan)
		}()
		defer providerUtils.ReleaseStreamingResponse(ctx, resp)

		// Decompress gzip-encoded streams transparently (no-op for non-gzip)
		reader, releaseGzip := providerUtils.DecompressStreamBody(resp)
		defer releaseGzip()

		// Wrap reader with idle timeout to detect stalled streams.
		reader, stopIdleTimeout := providerUtils.NewIdleTimeoutReader(reader, resp.BodyStream(), providerUtils.GetStreamIdleTimeout(ctx), ctx)
		defer stopIdleTimeout()

		// Setup cancellation handler to close the raw network stream on ctx cancellation,
		// which immediately unblocks any in-progress read (including reads blocked inside a gzip decompression layer).
		stopCancellation := providerUtils.SetupStreamCancellation(ctx, resp.BodyStream(), provider.logger)
		defer stopCancellation()

		lastChunkTime := startTime
		chunkIndex := 0

		// Setup SSE event reader for event+data format
		sseReader := providerUtils.GetSSEEventReader(ctx, reader)

		// Track last image data for final chunk
		var lastB64Data string
		var lastOutputFormat string
		// Accumulate all raw response chunks for complete stream history
		var rawResponseChunks []interface{}

		for {
			select {
			case <-ctx.Done():
				return
			default:
			}

			eventType, eventDataBytes, readErr := sseReader.ReadEvent()
			if readErr != nil {
				if ctx.Err() != nil {
					return
				}
				if readErr != io.EOF {
					enrichedErr := providerUtils.EnrichError(ctx, providerUtils.NewGatewayOperationError("stream read error", readErr), jsonData, nil, sendBackRawRequest, sendBackRawResponse, latency)
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, enrichedErr, responseChan, provider.logger, postHookSpanFinalizer)
				}
				break
			}

			eventData := string(eventDataBytes)
			if eventType == "" && eventData == "" {
				continue
			}

			// Process the complete event
			switch eventType {
			case "output":
				// Check if data is a data URI (image) or plain text
				var b64Data, outputFormat string
				if strings.HasPrefix(eventData, "data:") {
					// Parse image data from data URI
					var mimeType string
					b64Data, mimeType = parseDataURIImage(eventData)

					// Extract output format from MIME type
					if mimeType != "" {
						// Convert "image/webp" to "webp"
						parts := strings.Split(mimeType, "/")
						if len(parts) == 2 {
							outputFormat = parts[1]
						}
					}
				} else {
					// For non-data-URI output, skip for image edit
					provider.logger.Debug(fmt.Sprintf("Received non-data-URI output: %s", eventData[:min(100, len(eventData))]))
					continue
				}

				// Create chunk (use ImageEditEventTypePartial)
				chunk := &schemas.GatewayImageGenerationStreamResponse{
					Type:         schemas.ImageEditEventTypePartial,
					Index:        0,
					ChunkIndex:   chunkIndex,
					B64JSON:      b64Data,
					CreatedAt:    time.Now().Unix(),
					OutputFormat: outputFormat,
					ExtraFields: schemas.GatewayResponseExtraFields{
						ChunkIndex: chunkIndex,
						Latency:    time.Since(lastChunkTime).Milliseconds(),
					},
				}

				// Accumulate raw response chunks if enabled
				if sendBackRawResponse {
					rawResponseChunks = append(rawResponseChunks, ReplicateSSEEvent{Event: eventType, Data: eventData})
				}

				// Track last image data for final chunk
				lastB64Data = b64Data
				lastOutputFormat = outputFormat

				lastChunkTime = time.Now()
				chunkIndex++

				providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
					providerUtils.GetGatewayResponseForStreamResponse(nil, nil, nil, nil, nil, chunk),
					responseChan, postHookSpanFinalizer)

			case "done":
				// Parse done event data
				var doneData ReplicateDoneEvent
				if eventData != "" && eventData != "{}" {
					if err := sonic.Unmarshal(eventDataBytes, &doneData); err != nil {
						provider.logger.Warn(fmt.Sprintf("Failed to parse done event data: %v", err))
					}
				}

				// Check for cancellation or error
				switch doneData.Reason {
				case "canceled":
					gatewayErr := providerUtils.NewGatewayOperationError(
						"prediction was canceled",
						fmt.Errorf("stream ended: prediction canceled"))
					if sendBackRawResponse && len(rawResponseChunks) > 0 {
						gatewayErr.ExtraFields.RawResponse = rawResponseChunks
					}
					gatewayErr = providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, sendBackRawRequest, sendBackRawResponse, latency)
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, gatewayErr, responseChan, provider.logger, postHookSpanFinalizer)
					return
				case "error":
					gatewayErr := providerUtils.NewGatewayOperationError(
						"prediction failed",
						fmt.Errorf("stream ended with error"))
					if sendBackRawResponse && len(rawResponseChunks) > 0 {
						gatewayErr.ExtraFields.RawResponse = rawResponseChunks
					}
					gatewayErr = providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, sendBackRawRequest, sendBackRawResponse, latency)
					ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
					providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, gatewayErr, responseChan, provider.logger, postHookSpanFinalizer)
					return
				}

				// Send completion chunk (success case)
				finalChunk := &schemas.GatewayImageGenerationStreamResponse{
					Type:         schemas.ImageEditEventTypeCompleted,
					Index:        0,
					ChunkIndex:   chunkIndex,
					B64JSON:      lastB64Data,
					CreatedAt:    time.Now().Unix(),
					OutputFormat: lastOutputFormat,
					ExtraFields: schemas.GatewayResponseExtraFields{
						ChunkIndex: chunkIndex,
						Latency:    time.Since(startTime).Milliseconds(),
					},
				}

				if sendBackRawRequest {
					providerUtils.ParseAndSetRawRequest(&finalChunk.ExtraFields, jsonData)
				}
				if sendBackRawResponse {
					rawResponseChunks = append(rawResponseChunks, ReplicateSSEEvent{Event: eventType, Data: eventData})
					finalChunk.ExtraFields.RawResponse = rawResponseChunks
				}

				ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
				providerUtils.ProcessAndSendResponse(ctx, postHookRunner,
					providerUtils.GetGatewayResponseForStreamResponse(nil, nil, nil, nil, nil, finalChunk),
					responseChan, postHookSpanFinalizer)
				return

			case "error":
				// Parse error event
				var errorData ReplicateErrorEvent
				if err := sonic.Unmarshal(eventDataBytes, &errorData); err != nil {
					provider.logger.Warn(fmt.Sprintf("Failed to parse error event: %v", err))
					errorData.Detail = eventData
				}

				gatewayErr := providerUtils.NewGatewayOperationError(
					"stream error",
					fmt.Errorf("%s", errorData.Detail))
				if sendBackRawResponse {
					rawResponseChunks = append(rawResponseChunks, ReplicateSSEEvent{Event: eventType, Data: eventData})
					gatewayErr.ExtraFields.RawResponse = rawResponseChunks
				}
				gatewayErr = providerUtils.EnrichError(ctx, gatewayErr, jsonData, nil, sendBackRawRequest, sendBackRawResponse, latency)
				ctx.SetValue(schemas.GatewayContextKeyStreamEndIndicator, true)
				providerUtils.ProcessAndSendGatewayError(ctx, postHookRunner, gatewayErr, responseChan, provider.logger, postHookSpanFinalizer)
				return
			}
		}
	}()

	return responseChan, nil
}

// ImageVariation is not supported by the Replicate provider.
func (provider *ReplicateProvider) ImageVariation(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayImageVariationRequest) (*schemas.GatewayImageGenerationResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.ImageVariationRequest, provider.GetProviderKey())
}

// VideoGeneration performs a video generation request to Replicate's API.
func (provider *ReplicateProvider) VideoGeneration(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayVideoGenerationRequest) (*schemas.GatewayVideoGenerationResponse, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.VideoGenerationRequest); err != nil {
		return nil, err
	}

	// Convert Gateway request to Replicate format
	jsonData, gatewayErr := providerUtils.CheckContextAndGetRequestBody(
		ctx,
		request,
		func() (providerUtils.RequestBodyWithExtraParams, error) {
			return ToReplicateVideoGenerationInput(request)
		})
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Create prediction asynchronously and return job ID without polling.
	predictionURL := buildPredictionURL(
		ctx,
		provider.networkConfig.BaseURL,
		request.Model,
		provider.customProviderConfig,
		schemas.VideoGenerationRequest,
		useDeploymentsEndpoint(ctx, key),
	)

	// Create prediction with appropriate mode
	prediction, rawResponse, latency, providerResponseHeaders, err := createPrediction(
		ctx,
		provider.client,
		jsonData,
		key,
		providerUtils.GetPathFromContext(ctx, predictionURL),
		provider.networkConfig.ExtraHeaders,
		false,
		provider.logger,
		provider.sendBackRawRequest,
		provider.sendBackRawResponse,
	)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}

	if providerResponseHeaders != nil {
		ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)
	}

	// Convert to Gateway response
	gatewayResponse, err := ToGatewayVideoGenerationResponse(prediction)
	if err != nil {
		return nil, providerUtils.EnrichError(ctx, err, jsonData, nil, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}
	gatewayResponse.ID = providerUtils.AddVideoIDProviderSuffix(gatewayResponse.ID, schemas.Replicate)

	// Set extra fields
	gatewayResponse.ExtraFields.Latency = latency.Milliseconds()
	gatewayResponse.ExtraFields.ProviderResponseHeaders = providerResponseHeaders
	if providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest) {
		providerUtils.ParseAndSetRawRequest(&gatewayResponse.ExtraFields, jsonData)
	}
	if providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse) {
		gatewayResponse.ExtraFields.RawResponse = rawResponse
	}

	return gatewayResponse, nil
}

// VideoRetrieve fetches the status/output of a Replicate video generation job.
func (provider *ReplicateProvider) VideoRetrieve(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayVideoRetrieveRequest) (*schemas.GatewayVideoGenerationResponse, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.VideoRetrieveRequest); err != nil {
		return nil, err
	}

	providerName := provider.GetProviderKey()
	if request.ID == "" {
		return nil, providerUtils.NewGatewayOperationError("video_id is required", nil)
	}

	videoID := providerUtils.StripVideoIDProviderSuffix(request.ID, providerName)
	// Build URL to fetch the prediction by ID.
	predictionURL := provider.buildRequestURL(ctx, "/v1/predictions/"+videoID, schemas.VideoRetrieveRequest)

	req := fasthttp.AcquireRequest()
	resp := fasthttp.AcquireResponse()
	defer fasthttp.ReleaseRequest(req)
	defer fasthttp.ReleaseResponse(resp)

	providerUtils.SetExtraHeaders(ctx, req, provider.networkConfig.ExtraHeaders, nil)
	req.SetRequestURI(predictionURL)
	req.Header.SetMethod(http.MethodGet)
	req.Header.SetContentType("application/json")
	if key.Value.GetValue() != "" {
		req.Header.Set("Authorization", "Bearer "+key.Value.GetValue())
	}

	latency, gatewayErr, wait := providerUtils.MakeRequestWithContext(ctx, provider.client, req, resp)
	defer wait()
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	if resp.StatusCode() != fasthttp.StatusOK {
		return nil, providerUtils.EnrichError(
			ctx,
			parseReplicateError(resp.Body(), resp.StatusCode()),
			nil,
			nil,
			provider.sendBackRawRequest,
			provider.sendBackRawResponse,
			latency,
		)
	}

	providerResponseHeaders := providerUtils.ExtractProviderResponseHeaders(resp)
	ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)

	body, err := providerUtils.CheckAndDecodeBody(resp)
	if err != nil {
		return nil, providerUtils.NewGatewayOperationError(schemas.ErrProviderResponseDecode, err)
	}

	sendBackRawResponse := providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse)
	var prediction ReplicatePredictionResponse
	_, rawResponse, gatewayErr := providerUtils.HandleProviderResponse(body, &prediction, nil, false, sendBackRawResponse)
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	gatewayResponse, convertErr := ToGatewayVideoGenerationResponse(&prediction)
	if convertErr != nil {
		return nil, providerUtils.EnrichError(ctx, convertErr, nil, body, provider.sendBackRawRequest, provider.sendBackRawResponse, latency)
	}
	gatewayResponse.ID = providerUtils.AddVideoIDProviderSuffix(gatewayResponse.ID, providerName)

	gatewayResponse.ExtraFields.Latency = latency.Milliseconds()
	gatewayResponse.ExtraFields.ProviderResponseHeaders = providerResponseHeaders
	if sendBackRawResponse {
		gatewayResponse.ExtraFields.RawResponse = rawResponse
	}

	return gatewayResponse, nil
}

// VideoDownload is not supported by the Replicate provider.
func (provider *ReplicateProvider) VideoDownload(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayVideoDownloadRequest) (*schemas.GatewayVideoDownloadResponse, *schemas.GatewayError) {
	if err := providerUtils.CheckOperationAllowed(schemas.Replicate, provider.customProviderConfig, schemas.VideoDownloadRequest); err != nil {
		return nil, err
	}
	if request.ID == "" {
		return nil, providerUtils.NewGatewayOperationError("video_id is required", nil)
	}
	// Retrieve latest status/output first.
	gatewayVideoRetrieveRequest := &schemas.GatewayVideoRetrieveRequest{
		Provider: request.Provider,
		ID:       request.ID,
	}
	videoResp, gatewayErr := provider.VideoRetrieve(ctx, key, gatewayVideoRetrieveRequest)
	if gatewayErr != nil {
		return nil, gatewayErr
	}
	if videoResp.Status != schemas.VideoStatusCompleted {
		return nil, providerUtils.NewGatewayOperationError(
			fmt.Sprintf("video not ready, current status: %s", videoResp.Status),
			nil)
	}
	if len(videoResp.Videos) == 0 {
		return nil, providerUtils.NewGatewayOperationError("video URL not available", nil)
	}
	var videoUrl string
	if videoResp.Videos[0].URL != nil {
		videoUrl = *videoResp.Videos[0].URL
	}
	if videoUrl == "" {
		return nil, providerUtils.NewGatewayOperationError("invalid video output type", nil)
	}
	req := fasthttp.AcquireRequest()
	resp := fasthttp.AcquireResponse()
	defer fasthttp.ReleaseRequest(req)
	defer fasthttp.ReleaseResponse(resp)
	req.SetRequestURI(videoUrl)
	req.Header.SetMethod(http.MethodGet)
	// Some output URLs are signed and don't need auth, but keep auth if present.
	if key.Value.GetValue() != "" {
		req.Header.Set("Authorization", "Bearer "+key.Value.GetValue())
	}
	latency, gatewayErr, wait := providerUtils.MakeRequestWithContext(ctx, provider.client, req, resp)
	defer wait()
	if gatewayErr != nil {
		return nil, gatewayErr
	}
	if resp.StatusCode() != fasthttp.StatusOK {
		return nil, providerUtils.SetErrorLatency(providerUtils.NewGatewayOperationError(
			fmt.Sprintf("failed to download video: HTTP %d", resp.StatusCode()),
			nil), latency)
	}

	providerResponseHeaders := providerUtils.ExtractProviderResponseHeaders(resp)
	ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)

	body, err := providerUtils.CheckAndDecodeBody(resp)
	if err != nil {
		return nil, providerUtils.NewGatewayOperationError(schemas.ErrProviderResponseDecode, err)
	}
	contentType := string(resp.Header.ContentType())
	if contentType == "" {
		contentType = "video/mp4"
	}
	content := append([]byte(nil), body...)
	gatewayResp := &schemas.GatewayVideoDownloadResponse{
		VideoID:     request.ID,
		Content:     content,
		ContentType: contentType,
	}

	gatewayResp.ExtraFields.Latency = latency.Milliseconds()
	gatewayResp.ExtraFields.ProviderResponseHeaders = providerResponseHeaders

	return gatewayResp, nil
}

// VideoDelete is not supported by replicate provider.
func (provider *ReplicateProvider) VideoDelete(_ *schemas.GatewayContext, _ schemas.Key, _ *schemas.GatewayVideoDeleteRequest) (*schemas.GatewayVideoDeleteResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.VideoDeleteRequest, provider.GetProviderKey())
}

// VideoList is not supported by replicate provider.
func (provider *ReplicateProvider) VideoList(_ *schemas.GatewayContext, _ schemas.Key, _ *schemas.GatewayVideoListRequest) (*schemas.GatewayVideoListResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.VideoListRequest, provider.GetProviderKey())
}

// VideoRemix is not supported by replicate provider.
func (provider *ReplicateProvider) VideoRemix(_ *schemas.GatewayContext, _ schemas.Key, _ *schemas.GatewayVideoRemixRequest) (*schemas.GatewayVideoGenerationResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.VideoRemixRequest, provider.GetProviderKey())
}

// BatchCreate is not supported by replicate provider.
func (provider *ReplicateProvider) BatchCreate(_ *schemas.GatewayContext, _ schemas.Key, _ *schemas.GatewayBatchCreateRequest) (*schemas.GatewayBatchCreateResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.BatchCreateRequest, provider.GetProviderKey())
}

// BatchList is not supported by replicate provider.
func (provider *ReplicateProvider) BatchList(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayBatchListRequest) (*schemas.GatewayBatchListResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.BatchListRequest, provider.GetProviderKey())
}

// BatchRetrieve is not supported by replicate provider.
func (provider *ReplicateProvider) BatchRetrieve(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayBatchRetrieveRequest) (*schemas.GatewayBatchRetrieveResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.BatchRetrieveRequest, provider.GetProviderKey())
}

// BatchCancel is not supported by replicate provider.
func (provider *ReplicateProvider) BatchCancel(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayBatchCancelRequest) (*schemas.GatewayBatchCancelResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.BatchCancelRequest, provider.GetProviderKey())
}

// BatchDelete is not supported by replicate provider.
func (provider *ReplicateProvider) BatchDelete(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayBatchDeleteRequest) (*schemas.GatewayBatchDeleteResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.BatchDeleteRequest, provider.GetProviderKey())
}

// BatchResults is not supported by replicate provider.
func (provider *ReplicateProvider) BatchResults(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayBatchResultsRequest) (*schemas.GatewayBatchResultsResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.BatchResultsRequest, provider.GetProviderKey())
}

// FileUpload uploads a file to Replicate's Files API.
func (provider *ReplicateProvider) FileUpload(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayFileUploadRequest) (*schemas.GatewayFileUploadResponse, *schemas.GatewayError) {
	providerName := provider.GetProviderKey()

	if len(request.File) == 0 {
		return nil, providerUtils.NewGatewayOperationError("file content is required", nil)
	}

	// Create multipart form data
	var buf bytes.Buffer
	writer := multipart.NewWriter(&buf)

	// Add file field (content)
	filename := request.Filename
	if filename == "" {
		filename = "file"
	}

	// Determine content type - use from request or infer from filename
	contentType := "application/octet-stream"
	if request.ContentType != nil && *request.ContentType != "" {
		contentType = *request.ContentType
	} else {
		// Try to infer from filename extension
		if strings.HasSuffix(filename, ".json") {
			contentType = "application/json"
		} else if strings.HasSuffix(filename, ".jsonl") {
			contentType = "application/x-ndjson"
		} else if strings.HasSuffix(filename, ".txt") {
			contentType = "text/plain"
		} else if strings.HasSuffix(filename, ".zip") {
			contentType = "application/zip"
		}
	}

	// Add filename field if provided
	if filename != "" {
		if err := writer.WriteField("filename", filename); err != nil {
			return nil, providerUtils.NewGatewayOperationError("failed to write filename field", err)
		}
	}

	// Add type field (content type)
	if err := writer.WriteField("type", contentType); err != nil {
		return nil, providerUtils.NewGatewayOperationError("failed to write type field", err)
	}

	// Add metadata field if provided
	if request.ExtraParams != nil {
		if metadata, ok := request.ExtraParams["metadata"].(map[string]interface{}); ok {
			if len(metadata) > 0 {
				metadataJSON, err := providerUtils.MarshalSorted(metadata)
				if err != nil {
					return nil, providerUtils.NewGatewayOperationError("failed to marshal metadata", err)
				}
				h := make(textproto.MIMEHeader)
				h.Set("Content-Disposition", `form-data; name="metadata"`)
				h.Set("Content-Type", "application/json")
				metadataPart, err := writer.CreatePart(h)
				if err != nil {
					return nil, providerUtils.NewGatewayOperationError("failed to create metadata part", err)
				}
				if _, err := metadataPart.Write(metadataJSON); err != nil {
					return nil, providerUtils.NewGatewayOperationError("failed to write metadata", err)
				}
			}
		}
	}

	// Create form file with proper headers
	h := make(textproto.MIMEHeader)
	h.Set("Content-Disposition", fmt.Sprintf(`form-data; name="content"; filename="%s"`, filename))
	h.Set("Content-Type", contentType)

	part, err := writer.CreatePart(h)
	if err != nil {
		return nil, providerUtils.NewGatewayOperationError("failed to create form file", err)
	}
	if _, err := part.Write(request.File); err != nil {
		return nil, providerUtils.NewGatewayOperationError("failed to write file content", err)
	}

	if err := writer.Close(); err != nil {
		return nil, providerUtils.NewGatewayOperationError("failed to close multipart writer", err)
	}

	// Create request
	req := fasthttp.AcquireRequest()
	resp := fasthttp.AcquireResponse()
	defer fasthttp.ReleaseRequest(req)
	defer fasthttp.ReleaseResponse(resp)

	// Set headers
	providerUtils.SetExtraHeaders(ctx, req, provider.networkConfig.ExtraHeaders, nil)
	req.SetRequestURI(provider.networkConfig.BaseURL + "/v1/files")
	req.Header.SetMethod(http.MethodPost)
	req.Header.SetContentType(writer.FormDataContentType())

	if key.Value.GetValue() != "" {
		req.Header.Set("Authorization", "Bearer "+key.Value.GetValue())
	}

	req.SetBody(buf.Bytes())

	// Make request
	latency, gatewayErr, wait := providerUtils.MakeRequestWithContext(ctx, provider.client, req, resp)
	defer wait()
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Handle error response
	if resp.StatusCode() != fasthttp.StatusOK && resp.StatusCode() != fasthttp.StatusCreated {
		provider.logger.Debug("error from %s provider: %s", providerName, string(resp.Body()))
		return nil, providerUtils.SetErrorLatency(parseReplicateError(resp.Body(), resp.StatusCode()), latency)
	}

	body, err := providerUtils.CheckAndDecodeBody(resp)
	if err != nil {
		return nil, providerUtils.NewGatewayOperationError(schemas.ErrProviderResponseDecode, err)
	}

	var replicateResp ReplicateFileResponse
	sendBackRawRequest := providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest)
	sendBackRawResponse := providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse)
	rawRequest, rawResponse, gatewayErr := providerUtils.HandleProviderResponse(body, &replicateResp, nil, sendBackRawRequest, sendBackRawResponse)
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	fileResponse := replicateResp.ToGatewayFileUploadResponse(providerName, latency, sendBackRawRequest, sendBackRawResponse, rawRequest, rawResponse)
	providerResponseHeaders := providerUtils.ExtractProviderResponseHeaders(resp)
	fileResponse.ExtraFields.ProviderResponseHeaders = providerResponseHeaders
	ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)
	return fileResponse, nil
}

// FileList lists files using serial pagination across keys.
// Exhausts all pages from one key before moving to the next.
func (provider *ReplicateProvider) FileList(ctx *schemas.GatewayContext, keys []schemas.Key, request *schemas.GatewayFileListRequest) (*schemas.GatewayFileListResponse, *schemas.GatewayError) {
	providerName := provider.GetProviderKey()
	sendBackRawResponse := providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse)
	sendBackRawRequest := providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest)

	// Initialize serial pagination helper (Replicate uses cursor-based pagination)
	// allowNativeCursorFallback=false: Replicate's cursor is a full URL, so passing an
	// unrecognised value through would produce a malformed request rather than a clean API error.
	helper, err := providerUtils.NewSerialListHelper(keys, request.After, provider.logger, false)
	if err != nil {
		return nil, providerUtils.NewGatewayOperationError("invalid pagination cursor", err)
	}

	// Get current key to query
	key, nativeCursor, ok := helper.GetCurrentKey()
	if !ok {
		// All keys exhausted
		return &schemas.GatewayFileListResponse{
			Object:  "list",
			Data:    []schemas.FileObject{},
			HasMore: false,
		}, nil
	}

	// Create request
	req := fasthttp.AcquireRequest()
	resp := fasthttp.AcquireResponse()
	defer fasthttp.ReleaseRequest(req)
	defer fasthttp.ReleaseResponse(resp)

	// Build URL with query params
	requestURL := provider.networkConfig.BaseURL + "/v1/files"
	values := url.Values{}
	if request.Limit > 0 {
		values.Set("limit", fmt.Sprintf("%d", request.Limit))
	}
	// Use native cursor from serial helper (Replicate pagination URL)
	if nativeCursor != "" {
		// For Replicate, the cursor is actually the full next URL
		requestURL = nativeCursor
	} else if encodedValues := values.Encode(); encodedValues != "" {
		requestURL += "?" + encodedValues
	}

	// Set headers
	providerUtils.SetExtraHeaders(ctx, req, provider.networkConfig.ExtraHeaders, nil)
	req.SetRequestURI(requestURL)
	req.Header.SetMethod(http.MethodGet)
	req.Header.SetContentType("application/json")

	if key.Value.GetValue() != "" {
		req.Header.Set("Authorization", "Bearer "+key.Value.GetValue())
	}

	// Make request
	latency, gatewayErr, wait := providerUtils.MakeRequestWithContext(ctx, provider.client, req, resp)
	defer wait()
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Handle error response
	if resp.StatusCode() != fasthttp.StatusOK {
		provider.logger.Debug("error from %s provider: %s", providerName, string(resp.Body()))
		return nil, providerUtils.SetErrorLatency(parseReplicateError(resp.Body(), resp.StatusCode()), latency)
	}

	body, decodeErr := providerUtils.CheckAndDecodeBody(resp)
	if decodeErr != nil {
		return nil, providerUtils.NewGatewayOperationError(schemas.ErrProviderResponseDecode, decodeErr)
	}

	var replicateResp ReplicateFileListResponse
	_, _, gatewayErr = providerUtils.HandleProviderResponse(body, &replicateResp, nil, sendBackRawRequest, sendBackRawResponse)
	if gatewayErr != nil {
		return nil, gatewayErr
	}

	// Convert files to Gateway format
	files := make([]schemas.FileObject, 0, len(replicateResp.Results))
	for _, file := range replicateResp.Results {
		files = append(files, schemas.FileObject{
			ID:        file.ID,
			Object:    "file",
			Bytes:     file.Size,
			CreatedAt: ParseReplicateTimestamp(file.CreatedAt),
			Filename:  file.Name,
			Purpose:   schemas.FilePurposeBatch,
			Status:    ToGatewayFileStatus(&file),
		})
	}

	// Build cursor for next request
	// Replicate uses full URL for pagination
	var nextCursor string
	hasMore := false
	if replicateResp.Next != nil && *replicateResp.Next != "" {
		nextCursor = *replicateResp.Next
		hasMore = true
	}

	// Use helper to build proper cursor with key index
	finalCursor, finalHasMore := helper.BuildNextCursor(hasMore, nextCursor)

	// Convert to Gateway response
	providerResponseHeaders := providerUtils.ExtractProviderResponseHeaders(resp)
	ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)

	gatewayResp := &schemas.GatewayFileListResponse{
		Object:  "list",
		Data:    files,
		HasMore: finalHasMore,
		ExtraFields: schemas.GatewayResponseExtraFields{
			Latency:                 latency.Milliseconds(),
			ProviderResponseHeaders: providerResponseHeaders,
		},
	}
	if finalCursor != "" {
		gatewayResp.After = &finalCursor
	}

	return gatewayResp, nil
}

// FileRetrieve retrieves file metadata from Replicate's Files API by trying each key until found.
func (provider *ReplicateProvider) FileRetrieve(ctx *schemas.GatewayContext, keys []schemas.Key, request *schemas.GatewayFileRetrieveRequest) (*schemas.GatewayFileRetrieveResponse, *schemas.GatewayError) {
	providerName := provider.GetProviderKey()

	if request.FileID == "" {
		return nil, providerUtils.NewGatewayOperationError("file_id is required", nil)
	}

	sendBackRawRequest := providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest)
	sendBackRawResponse := providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse)

	var lastErr *schemas.GatewayError
	for _, key := range keys {
		// Create request
		req := fasthttp.AcquireRequest()
		resp := fasthttp.AcquireResponse()

		// Set headers
		providerUtils.SetExtraHeaders(ctx, req, provider.networkConfig.ExtraHeaders, nil)
		req.SetRequestURI(provider.networkConfig.BaseURL + "/v1/files/" + url.PathEscape(request.FileID))
		req.Header.SetMethod(http.MethodGet)
		req.Header.SetContentType("application/json")

		if key.Value.GetValue() != "" {
			req.Header.Set("Authorization", "Bearer "+key.Value.GetValue())
		}

		// Make request
		latency, gatewayErr, wait := providerUtils.MakeRequestWithContext(ctx, provider.client, req, resp)
		wait()
		if gatewayErr != nil {
			fasthttp.ReleaseRequest(req)
			fasthttp.ReleaseResponse(resp)
			lastErr = gatewayErr
			continue
		}

		// Handle error response
		if resp.StatusCode() != fasthttp.StatusOK {
			provider.logger.Debug("error from %s provider: %s", providerName, string(resp.Body()))
			lastErr = parseReplicateError(resp.Body(), resp.StatusCode())
			fasthttp.ReleaseRequest(req)
			fasthttp.ReleaseResponse(resp)
			continue
		}

		body, err := providerUtils.CheckAndDecodeBody(resp)
		if err != nil {
			fasthttp.ReleaseRequest(req)
			fasthttp.ReleaseResponse(resp)
			lastErr = providerUtils.NewGatewayOperationError(schemas.ErrProviderResponseDecode, err)
			continue
		}

		var replicateResp ReplicateFileResponse
		rawRequest, rawResponse, gatewayErr := providerUtils.HandleProviderResponse(body, &replicateResp, nil, sendBackRawRequest, sendBackRawResponse)
		if gatewayErr != nil {
			fasthttp.ReleaseRequest(req)
			fasthttp.ReleaseResponse(resp)
			lastErr = gatewayErr
			continue
		}

		providerResponseHeaders := providerUtils.ExtractProviderResponseHeaders(resp)
		fasthttp.ReleaseRequest(req)
		fasthttp.ReleaseResponse(resp)

		ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)

		fileRetrieveResponse := replicateResp.ToGatewayFileRetrieveResponse(providerName, latency, sendBackRawRequest, sendBackRawResponse, rawRequest, rawResponse)
		fileRetrieveResponse.ExtraFields.ProviderResponseHeaders = providerResponseHeaders
		return fileRetrieveResponse, nil
	}

	return nil, lastErr
}

// FileDelete deletes a file from Replicate's Files API by trying each key until successful.
func (provider *ReplicateProvider) FileDelete(ctx *schemas.GatewayContext, keys []schemas.Key, request *schemas.GatewayFileDeleteRequest) (*schemas.GatewayFileDeleteResponse, *schemas.GatewayError) {
	providerName := provider.GetProviderKey()

	if request.FileID == "" {
		return nil, providerUtils.NewGatewayOperationError("file_id is required", nil)
	}

	sendBackRawRequest := providerUtils.ShouldSendBackRawRequest(ctx, provider.sendBackRawRequest)
	sendBackRawResponse := providerUtils.ShouldSendBackRawResponse(ctx, provider.sendBackRawResponse)

	var lastErr *schemas.GatewayError
	for _, key := range keys {
		// Create request
		req := fasthttp.AcquireRequest()
		resp := fasthttp.AcquireResponse()

		// Set headers
		providerUtils.SetExtraHeaders(ctx, req, provider.networkConfig.ExtraHeaders, nil)
		req.SetRequestURI(provider.networkConfig.BaseURL + "/v1/files/" + url.PathEscape(request.FileID))
		req.Header.SetMethod(http.MethodDelete)
		req.Header.SetContentType("application/json")

		if key.Value.GetValue() != "" {
			req.Header.Set("Authorization", "Bearer "+key.Value.GetValue())
		}

		// Make request
		latency, gatewayErr, wait := providerUtils.MakeRequestWithContext(ctx, provider.client, req, resp)
		wait()
		if gatewayErr != nil {
			fasthttp.ReleaseRequest(req)
			fasthttp.ReleaseResponse(resp)
			lastErr = gatewayErr
			continue
		}

		// Handle success response (204 No Content is expected for DELETE)
		if resp.StatusCode() == fasthttp.StatusNoContent {
			providerResponseHeaders := providerUtils.ExtractProviderResponseHeaders(resp)
			fasthttp.ReleaseRequest(req)
			fasthttp.ReleaseResponse(resp)
			ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)
			return &schemas.GatewayFileDeleteResponse{
				ID:      request.FileID,
				Object:  "file",
				Deleted: true,
				ExtraFields: schemas.GatewayResponseExtraFields{
					Latency:                 latency.Milliseconds(),
					ProviderResponseHeaders: providerResponseHeaders,
				},
			}, nil
		}

		// Handle error response
		if resp.StatusCode() != fasthttp.StatusOK {
			provider.logger.Debug("error from %s provider: %s", providerName, string(resp.Body()))
			lastErr = parseReplicateError(resp.Body(), resp.StatusCode())
			fasthttp.ReleaseRequest(req)
			fasthttp.ReleaseResponse(resp)
			continue
		}

		// Some APIs return 200 with body, parse it
		body, err := providerUtils.CheckAndDecodeBody(resp)
		if err != nil {
			fasthttp.ReleaseRequest(req)
			fasthttp.ReleaseResponse(resp)
			lastErr = providerUtils.NewGatewayOperationError(schemas.ErrProviderResponseDecode, err)
			continue
		}

		// Try to parse response body if present
		var deleteResp map[string]interface{}
		rawRequest, rawResponse, gatewayErr := providerUtils.HandleProviderResponse(body, &deleteResp, nil, sendBackRawRequest, sendBackRawResponse)
		if gatewayErr != nil {
			fasthttp.ReleaseRequest(req)
			fasthttp.ReleaseResponse(resp)
			lastErr = gatewayErr
			continue
		}

		providerResponseHeaders := providerUtils.ExtractProviderResponseHeaders(resp)
		fasthttp.ReleaseRequest(req)
		fasthttp.ReleaseResponse(resp)

		ctx.SetValue(schemas.GatewayContextKeyProviderResponseHeaders, providerResponseHeaders)

		result := &schemas.GatewayFileDeleteResponse{
			ID:      request.FileID,
			Object:  "file",
			Deleted: true,
			ExtraFields: schemas.GatewayResponseExtraFields{
				Latency:                 latency.Milliseconds(),
				ProviderResponseHeaders: providerResponseHeaders,
			},
		}

		if sendBackRawRequest {
			result.ExtraFields.RawRequest = rawRequest
		}

		if sendBackRawResponse {
			result.ExtraFields.RawResponse = rawResponse
		}

		return result, nil
	}

	return nil, lastErr
}

// FileContent is not supported by replicate provider.
func (provider *ReplicateProvider) FileContent(ctx *schemas.GatewayContext, keys []schemas.Key, request *schemas.GatewayFileContentRequest) (*schemas.GatewayFileContentResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.FileContentRequest, provider.GetProviderKey())
}

func (provider *ReplicateProvider) CountTokens(_ *schemas.GatewayContext, _ schemas.Key, _ *schemas.GatewayResponsesRequest) (*schemas.GatewayCountTokensResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.CountTokensRequest, provider.GetProviderKey())
}

// Compaction is not supported by the Replicate provider.
func (provider *ReplicateProvider) Compaction(ctx *schemas.GatewayContext, key schemas.Key, request *schemas.GatewayCompactionRequest) (*schemas.GatewayCompactionResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.CompactionRequest, provider.GetProviderKey())
}

// ContainerCreate is not supported by replicate provider.
func (provider *ReplicateProvider) ContainerCreate(_ *schemas.GatewayContext, _ schemas.Key, _ *schemas.GatewayContainerCreateRequest) (*schemas.GatewayContainerCreateResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.ContainerCreateRequest, provider.GetProviderKey())
}

// ContainerList is not supported by replicate provider.
func (provider *ReplicateProvider) ContainerList(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayContainerListRequest) (*schemas.GatewayContainerListResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.ContainerListRequest, provider.GetProviderKey())
}

// ContainerRetrieve is not supported by replicate provider.
func (provider *ReplicateProvider) ContainerRetrieve(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayContainerRetrieveRequest) (*schemas.GatewayContainerRetrieveResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.ContainerRetrieveRequest, provider.GetProviderKey())
}

// ContainerDelete is not supported by replicate provider.
func (provider *ReplicateProvider) ContainerDelete(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayContainerDeleteRequest) (*schemas.GatewayContainerDeleteResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.ContainerDeleteRequest, provider.GetProviderKey())
}

// ContainerFileCreate is not supported by replicate provider.
func (provider *ReplicateProvider) ContainerFileCreate(_ *schemas.GatewayContext, _ schemas.Key, _ *schemas.GatewayContainerFileCreateRequest) (*schemas.GatewayContainerFileCreateResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.ContainerFileCreateRequest, provider.GetProviderKey())
}

// ContainerFileList is not supported by replicate provider.
func (provider *ReplicateProvider) ContainerFileList(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayContainerFileListRequest) (*schemas.GatewayContainerFileListResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.ContainerFileListRequest, provider.GetProviderKey())
}

// ContainerFileRetrieve is not supported by replicate provider.
func (provider *ReplicateProvider) ContainerFileRetrieve(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayContainerFileRetrieveRequest) (*schemas.GatewayContainerFileRetrieveResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.ContainerFileRetrieveRequest, provider.GetProviderKey())
}

// ContainerFileContent is not supported by replicate provider.
func (provider *ReplicateProvider) ContainerFileContent(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayContainerFileContentRequest) (*schemas.GatewayContainerFileContentResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.ContainerFileContentRequest, provider.GetProviderKey())
}

// ContainerFileDelete is not supported by replicate provider.
func (provider *ReplicateProvider) ContainerFileDelete(_ *schemas.GatewayContext, _ []schemas.Key, _ *schemas.GatewayContainerFileDeleteRequest) (*schemas.GatewayContainerFileDeleteResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.ContainerFileDeleteRequest, provider.GetProviderKey())
}

// Passthrough is not supported by the Replicate provider.
func (provider *ReplicateProvider) Passthrough(_ *schemas.GatewayContext, _ schemas.Key, _ *schemas.GatewayPassthroughRequest) (*schemas.GatewayPassthroughResponse, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.PassthroughRequest, provider.GetProviderKey())
}

func (provider *ReplicateProvider) PassthroughStream(_ *schemas.GatewayContext, _ schemas.PostHookRunner, _ func(context.Context), _ schemas.Key, _ *schemas.GatewayPassthroughRequest) (chan *schemas.GatewayStreamChunk, *schemas.GatewayError) {
	return nil, providerUtils.NewUnsupportedOperationError(schemas.PassthroughStreamRequest, provider.GetProviderKey())
}
