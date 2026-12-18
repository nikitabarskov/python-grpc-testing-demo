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

# Format Python code
format:
    uv run ruff format
    uv run ruff check --fix

# Format check, lint and type check Python code
check:
    uv run ruff format --check
    uv run ruff check
    uv run ty check

# Run tests
test *args:
    uv run pytest {{ args }}
