.PHONY: help setup run usd eur cny forecast all-currencies clean clean-all

# Параметры по умолчанию (можно переопределить при вызове: make forecast CURRENCY=GBP DAYS=14)
CURRENCY ?= USD
DAYS ?= 7
DATE_FROM ?= 01.01.2025
SCRIPT = currency_cbr_forecast.py

help: ## Показать список всех доступных команд
	@echo "Доступные команды для управления проектом прогнозирования курсов валют:"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

setup: ## Установить uv, инициализировать окружение и установить все зависимости
	@chmod +x setup_uv.sh
	@./setup_uv.sh

run: usd ## Запуск прогноза по умолчанию (доллар США на 7 дней)

usd: ## Построить прогноз курса доллара США (USD)
	@uv run $(SCRIPT) --currency USD --date-from $(DATE_FROM) --forecast-days $(DAYS)

eur: ## Построить прогноз курса евро (EUR)
	@uv run $(SCRIPT) --currency EUR --date-from $(DATE_FROM) --forecast-days $(DAYS)

cny: ## Построить прогноз курса китайского юаня (CNY)
	@uv run $(SCRIPT) --currency CNY --date-from $(DATE_FROM) --forecast-days $(DAYS)

forecast: ## Запуск с произвольными параметрами (пример: make forecast CURRENCY=TRY DAYS=10)
	@uv run $(SCRIPT) --currency $(CURRENCY) --date-from $(DATE_FROM) --forecast-days $(DAYS)

all-currencies: usd eur cny ## Последовательно построить прогнозы для USD, EUR и CNY

clean: ## Удалить сгенерированные графики, Excel-отчеты и логи
	@rm -f *.png *.xlsx *.log
	@echo "Временные файлы отчетов, графиков и логов удалены."

clean-all: clean ## Удалить отчеты, логи, а также виртуальное окружение .venv и кэш Python
	@rm -rf .venv __pycache__ .pytest_cache
	@echo "Полная очистка проекта завершена."
