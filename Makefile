.PHONY: init up seed models test smoke demo dev freeze eval load down

init:
	python3 tools/setup_env.py
	python3 tools/validate_data.py

up: init
	docker compose up -d --build --wait

seed:
	docker compose exec -T domain python -m domain_api.db
	docker compose exec -T agent python -m agent_api.rag ingest

models:
	docker compose exec -T agent python -m agent_api.rag models

test:
	python3 tools/experiment_offline.py
	python3 tools/experiment.py regression --out reports/regression-$$(date +%Y%m%d-%H%M%S)

smoke:
	docker compose exec -T agent python -m agent_api.rag_smoke
	docker compose exec -T agent python -m agent_api.stream_smoke
	docker compose exec -T agent python -m agent_api.agent_smoke --write

demo:
	docker compose exec -T agent python -m agent_api.client --user alice --dialog demo stream "Какой у меня тариф и есть ли сбои при загрузке файлов?"

dev:
	python3 tools/experiment.py run --split dev --mode both --out reports/dev-$$(date +%Y%m%d-%H%M%S)

freeze:
	python3 tools/experiment.py freeze

eval:
	python3 tools/experiment.py run --split eval --mode both --out reports/evaluation

# Override MODE only after reviewing the comparison; run the chosen safe version.
MODE ?= baseline
load:
	python3 tools/experiment.py load --mode $(MODE) --out reports/load

down:
	docker compose down
