package connectors

import (
	"context"
	"crypto/tls"
	"fmt"
	"strings"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/segmentio/kafka-go"
	"github.com/segmentio/kafka-go/sasl/plain"
)

func kafkaWriter(cfg Settings) (*kafka.Writer, error) {
	rawBrokers, err := configValueChecked(cfg.Config, "brokers")
	if err != nil {
		return nil, err
	}
	brokers := strings.Split(rawBrokers, ",")
	clean := make([]string, 0, len(brokers))
	for _, b := range brokers {
		b = strings.TrimSpace(b)
		if b != "" {
			clean = append(clean, b)
		}
	}
	if len(clean) == 0 {
		return nil, fmt.Errorf("kafka brokers is required")
	}
	topic, err := configValueChecked(cfg.Config, "topic")
	if err != nil {
		return nil, err
	}
	if topic == "" {
		return nil, fmt.Errorf("kafka topic is required")
	}
	transport := &kafka.Transport{}
	tlsVal, err := configValueChecked(cfg.Config, "tls")
	if err != nil {
		return nil, err
	}
	if strings.EqualFold(tlsVal, "true") || tlsVal == "1" || strings.EqualFold(tlsVal, "yes") {
		transport.TLS = &tls.Config{MinVersion: tls.VersionTLS12}
	}
	user, err := configValueChecked(cfg.Config, "username")
	if err != nil {
		return nil, err
	}
	pass, err := configValueChecked(cfg.Config, "password")
	if err != nil {
		return nil, err
	}
	if (user == "") != (pass == "") {
		return nil, fmt.Errorf("both kafka username and password are required when using SASL")
	}
	if user != "" && pass != "" {
		transport.SASL = plain.Mechanism{Username: user, Password: pass}
	}
	return &kafka.Writer{
		Addr:         kafka.TCP(clean...),
		Topic:        topic,
		Balancer:     &kafka.LeastBytes{},
		Transport:    transport,
		RequiredAcks: kafka.RequireOne,
		Async:        false,
	}, nil
}

func exportKafkaWithRuntime(ctx context.Context, rt *Runtime, cfg Settings, trace *schemas.Trace) error {
	if rt == nil {
		return exportKafka(ctx, cfg, trace)
	}
	client, err := rt.acquireKafkaWriter(cfg)
	if err != nil {
		return err
	}
	defer client.wg.Done()
	body, err := encodeEvent(traceEvent(trace))
	if err != nil {
		return err
	}
	return client.writer.WriteMessages(ctx, kafka.Message{
		Key:   []byte(trace.RequestID),
		Value: body,
		Time:  time.Now().UTC(),
	})
}

func exportKafka(ctx context.Context, cfg Settings, trace *schemas.Trace) error {
	writer, err := kafkaWriter(cfg)
	if err != nil {
		return err
	}
	defer writer.Close()
	body, err := encodeEvent(traceEvent(trace))
	if err != nil {
		return err
	}
	return writer.WriteMessages(ctx, kafka.Message{
		Key:   []byte(trace.RequestID),
		Value: body,
		Time:  time.Now().UTC(),
	})
}

func testKafka(ctx context.Context, cfg Settings) error {
	writer, err := kafkaWriter(cfg)
	if err != nil {
		return err
	}
	defer writer.Close()
	testCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	return writer.WriteMessages(testCtx, kafka.Message{
		Key:   []byte("gateway-connector-test"),
		Value: []byte(`{"message":"gateway connector test"}`),
		Time:  time.Now().UTC(),
	})
}
