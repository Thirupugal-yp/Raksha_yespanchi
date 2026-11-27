package keyselectors

import (
	"fmt"
	"math"
	"math/rand"

	"github.com/gateway/gateway/core/schemas"
)

// keyWeight converts a key weight into the integer used for selection.
// Negative, NaN and infinite weights count as 0 so a bad stored value can never
// make selection panic (rand.Intn panics on n <= 0) or skew the distribution.
func keyWeight(w float64) int {
	if math.IsNaN(w) || math.IsInf(w, 0) || w <= 0 {
		return 0
	}
	return int(w * 100) // Convert float to int for better performance
}

func WeightedRandom(ctx *schemas.GatewayContext, keys []schemas.Key, providerKey schemas.ModelProvider, model string) (schemas.Key, error) {
	if len(keys) == 0 {
		return schemas.Key{}, fmt.Errorf("no keys available for weighted selection")
	}
	// Use a weighted random selection based on key weights
	totalWeight := 0
	for _, key := range keys {
		totalWeight += keyWeight(key.Weight)
	}

	// If all keys have zero weight, fall back to uniform random selection
	if totalWeight <= 0 {
		return keys[rand.Intn(len(keys))], nil
	}

	// Use global thread-safe random (Go 1.20+) - no allocation, no syscall
	randomValue := rand.Intn(totalWeight)

	// Select key based on weight
	currentWeight := 0
	for _, key := range keys {
		currentWeight += keyWeight(key.Weight)
		if randomValue < currentWeight {
			return key, nil
		}
	}

	// Fallback to first key if something goes wrong
	return keys[0], nil
}
