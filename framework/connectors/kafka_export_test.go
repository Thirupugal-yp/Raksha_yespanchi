package connectors

import (
	"context"
	"io"
	"net"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gateway/gateway/core/schemas"
	"github.com/segmentio/kafka-go/protocol"
	"github.com/segmentio/kafka-go/protocol/apiversions"
	"github.com/segmentio/kafka-go/protocol/metadata"
	"github.com/segmentio/kafka-go/protocol/produce"
)

func TestKafkaExportsToLocalBroker(t *testing.T) {
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	addr := listener.Addr().(*net.TCPAddr)
	received := make(chan string, 8)
	var mu sync.Mutex
	connections := make(map[net.Conn]bool)
	var workers sync.WaitGroup
	workers.Add(1)
	go func() {
		defer workers.Done()
		for {
			conn, err := listener.Accept()
			if err != nil {
				return
			}
			mu.Lock()
			connections[conn] = true
			mu.Unlock()
			workers.Add(1)
			go func() {
				defer workers.Done()
				defer conn.Close()
				defer func() { mu.Lock(); delete(connections, conn); mu.Unlock() }()
				for {
					version, correlation, _, request, err := protocol.ReadRequest(conn)
					if err != nil {
						return
					}
					var response protocol.Message
					switch req := request.(type) {
					case *apiversions.Request:
						response = &apiversions.Response{ApiKeys: []apiversions.ApiKeyResponse{
							{ApiKey: int16(protocol.ApiVersions), MaxVersion: 2},
							{ApiKey: int16(protocol.Metadata), MaxVersion: 8},
							{ApiKey: int16(protocol.Produce), MaxVersion: 8},
						}}
					case *metadata.Request:
						response = &metadata.Response{
							Brokers:      []metadata.ResponseBroker{{NodeID: 1, Host: "127.0.0.1", Port: int32(addr.Port)}},
							ControllerID: 1,
							Topics: []metadata.ResponseTopic{{Name: "audit", Partitions: []metadata.ResponsePartition{{
								PartitionIndex: 0, LeaderID: 1, ReplicaNodes: []int32{1}, IsrNodes: []int32{1},
							}}}},
						}
					case *produce.Request:
						res := &produce.Response{}
						for _, topic := range req.Topics {
							rt := produce.ResponseTopic{Topic: topic.Topic}
							for _, partition := range topic.Partitions {
								for {
									record, err := partition.RecordSet.Records.ReadRecord()
									if err == io.EOF {
										break
									}
									if err != nil {
										return
									}
									body, err := protocol.ReadAll(record.Value)
									if err == nil {
										select {
										case received <- string(body):
										default:
										}
									}
								}
								rt.Partitions = append(rt.Partitions, produce.ResponsePartition{Partition: partition.Partition})
							}
							res.Topics = append(res.Topics, rt)
						}
						response = res
					default:
						return
					}
					if err := protocol.WriteResponse(conn, version, correlation, response); err != nil {
						return
					}
				}
			}()
		}
	}()
	t.Cleanup(func() {
		listener.Close()
		mu.Lock()
		for conn := range connections {
			conn.Close()
		}
		mu.Unlock()
		workers.Wait()
	})
	r := &Runtime{byName: make(map[string]Settings), enabled: make(map[string]bool)}
	r.ApplySettings(Settings{Name: "kafka", Enabled: true, Config: map[string]string{"brokers": listener.Addr().String(), "topic": "audit"}})
	defer r.Remove("kafka")
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()
	if err := r.ExportTrace(ctx, &schemas.Trace{TraceID: "audit-trace", RequestID: "audit-request"}); err != nil {
		t.Fatal(err)
	}
	select {
	case body := <-received:
		if !strings.Contains(body, "audit-trace") {
			t.Fatal("trace missing from Kafka record")
		}
	default:
		t.Fatal("broker did not receive record")
	}
}
