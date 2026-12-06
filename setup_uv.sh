#!/usr/bin/env bash
set -euo pipefail

# Настройки проекта
PROJECT_DIR="${1:-$(pwd)}"
PYTHON_VERSION="3.11"
SCRIPT_NAME="currency_cbr_forecast.py"

echo "=== Переход в директорию проекта: ${PROJECT_DIR} ==="
mkdir -p "${PROJECT_DIR}"
cd "${PROJECT_DIR}"

# 1. Проверка и установка uv при необходимости
if ! command -v uv &> /dev/null; then
    echo "=== Утилита uv не найдена. Выполняется установка... ==="
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
else
    echo "=== Утилита uv уже установлена: $(uv --version) ==="
fi

# 2. Инициализация проекта uv, если pyproject.toml отсутствует
if [ ! -f "pyproject.toml" ]; then
    echo "=== Инициализация проекта uv (Python ${PYTHON_VERSION}) ==="
    uv init --python "${PYTHON_VERSION}" --no-readme --no-pin-python
    # Удаляем стандартный шаблонный файл, создаваемый uv init
    rm -f main.py hello.py
else
    echo "=== Файл pyproject.toml уже существует, пропускаем инициализацию ==="
fi

# 3. Создание виртуального окружения (.venv) и установка всех зависимостей
echo "=== Установка необходимых библиотек через uv ==="
uv add \
    requests \
    beautifulsoup4 \
    pandas \
    numpy \
    matplotlib \
    scikit-learn \
    statsmodels \
    openpyxl \
    Pillow

# 4. Настройка прав на исполнение для Python-скрипта (если он уже в папке)
if [ -f "${SCRIPT_NAME}" ]; then
    echo "=== Выдача прав на исполнение (chmod +x) для ${SCRIPT_NAME} ==="
    chmod +x "${SCRIPT_NAME}"
    # Добавляем shebang в начало файла, если его там еще нет
    if ! head -n 1 "${SCRIPT_NAME}" | grep -q "^#!"; then
        sed -i '1i #!/usr/bin/env -S uv run --script' "${SCRIPT_NAME}"
    fi
else
    echo "=== Внимание: файл ${SCRIPT_NAME} не найден в текущей папке. Поместите его сюда перед запуском. ==="
fi

echo ""
echo "=== Установка и настройка успешно завершены! ==="
echo "Запустить скрипт можно командой:"
echo "  uv run ${SCRIPT_NAME} --currency USD --forecast-days 7"
