# List recipes
default:
    @just --list

# Install Python and dependencies
sync:
    uv sync

# Generate Python code from protos
generate:
    buf generate

# Lint protos
lint:
    buf lint

# Run tests
test *args:
    uv run pytest {{ args }}
