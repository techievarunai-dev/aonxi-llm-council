#!/bin/bash
# test_glm_when_ready.sh
# 
# Prepare environment and run direct GLM test once rate limit has recovered
# This script sets up the environment and runs the production-prompt GLM test
#
# Usage:
#   chmod +x test_glm_when_ready.sh
#   ./test_glm_when_ready.sh
#
# This will:
#   1. Navigate to the council directory
#   2. Load environment from .env
#   3. Run the direct GLM judge test with production prompt
#   4. Display 4 key diagnostics:
#      - HTTP response (200 or 429?)
#      - Raw output (what did GLM return?)
#      - Parse strategy (which fallback was needed?)
#      - Schema validation (valid scores?)

set -e

COUNCIL_DIR="/Users/varunmurugan/Downloads/council 2"
cd "$COUNCIL_DIR"

echo "=========================================="
echo "GLM Direct Test Setup"
echo "=========================================="
echo ""
echo "Directory: $COUNCIL_DIR"
echo "Loading environment from .env..."
echo ""

# Load environment
set -a
source .env
set +a

echo "✓ Environment loaded (OPENROUTER_API_KEY set)"
echo ""
echo "Running direct GLM test with production prompt..."
echo "=========================================="
echo ""

python test_glm_direct.py

exit_code=$?

echo ""
echo "=========================================="
if [ $exit_code -eq 0 ]; then
    echo "✅ Test passed: GLM returned valid scores"
    echo ""
    echo "NEXT STEP: Run full smoke test"
    echo "  python src/cli.py \"What is the capital of Australia?\""
    echo ""
    echo "After verifying both judges work, run:"
    echo "  python evals/run_eval.py"
else
    echo "❌ Test did not reach full validation"
    echo ""
    echo "NEXT STEP: Check output above for blockers"
    echo "  - HTTP 429 → rate limit still active"
    echo "  - Malformed JSON → extend parser"
    echo "  - Schema errors → GLM compatibility issue"
fi

exit $exit_code
