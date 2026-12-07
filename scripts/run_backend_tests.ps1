$ErrorActionPreference = "Stop"
docker compose -f docker-compose.yml -f docker-compose.override.yml run --rm api pytest -q
