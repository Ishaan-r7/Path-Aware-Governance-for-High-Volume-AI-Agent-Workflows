.PHONY: test harness live analyze generate benchmark report dashboard kafka-up kafka-down kafka-setup kafka-smoke distributed

PYTHON ?= python3
KAFKA_PYTHON ?= .venv/bin/python

test:
	$(PYTHON) -m unittest discover -s tests -v

harness:
	$(PYTHON) -m pathaware_governance.harness

# Real-model agents via local Ollama (default qwen3:8b). Override, e.g.:
#   make live LIVE_ARGS="--task all-team --repeats 3"
LIVE_ARGS ?= --task all-team
live:
	$(PYTHON) -m pathaware_governance.harness.live $(LIVE_ARGS)

# Analyze saved live runs, e.g. make analyze ANALYZE_ARGS="runs/<dir>"
ANALYZE_ARGS ?=
analyze:
	$(PYTHON) -m pathaware_governance.harness.analyze $(ANALYZE_ARGS)

generate:
	$(PYTHON) -m pathaware_governance.generator

benchmark:
	$(PYTHON) -m pathaware_governance.consistency --output benchmark-results
	$(PYTHON) -m pathaware_governance.benchmark --output benchmark-results

report:
	$(PYTHON) -m pathaware_governance.reporting --results benchmark-results

dashboard:
	$(PYTHON) -m pathaware_governance.dashboard --results benchmark-results

kafka-up:
	docker compose up -d --wait

kafka-down:
	docker compose stop

kafka-setup:
	$(KAFKA_PYTHON) -m pathaware_governance.streaming setup --partitions 12

kafka-smoke:
	$(KAFKA_PYTHON) -m pathaware_governance.kafka_smoke

distributed:
	$(KAFKA_PYTHON) -m pathaware_governance.distributed

