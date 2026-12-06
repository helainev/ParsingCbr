#!/usr/bin/env -S uv run --script
import argparse
import itertools
import logging
import warnings
from datetime import datetime, timedelta

import matplotlib.pyplot as plt
import numpy as np
import openpyxl
import pandas as pd
import requests
from bs4 import BeautifulSoup
from openpyxl.drawing.image import Image as XLImage
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error
from statsmodels.tsa.arima.model import ARIMA
from statsmodels.tsa.holtwinters import ExponentialSmoothing

warnings.filterwarnings("ignore")

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler("currency_forecast.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger(__name__)

# Коды популярных валют в системе ЦБ РФ
CURRENCY_CODES = {
    "USD": "R01235",
    "EUR": "R01239",
    "CNY": "R01375",
    "GBP": "R01035",
    "JPY": "R01820",
    "TRY": "R01700J",
    "KZT": "R01335",
    "BYN": "R01090B",
}


def parse_args():
    """Разбор аргументов командной строки."""
    parser = argparse.ArgumentParser(
        description="Парсинг курса валют ЦБ РФ, сравнение моделей и построение прогноза."
    )
    parser.add_argument(
        "--currency",
        type=str,
        default="USD",
        help="Код валюты (например: USD, EUR, CNY, GBP, JPY, TRY, KZT, BYN) или прямой код ЦБ (R01235).",
    )
    parser.add_argument(
        "--date-from",
        type=str,
        default="01.01.2025",
        help="Начальная дата в формате ДД.ММ.ГГГГ (по умолчанию: 01.01.2025).",
    )
    parser.add_argument(
        "--date-to",
        type=str,
        default=None,
        help="Конечная дата в формате ДД.ММ.ГГГГ (по умолчанию: текущая дата).",
    )
    parser.add_argument(
        "--test-days",
        type=int,
        default=14,
        help="Количество дней для валидации моделей (по умолчанию: 14).",
    )
    parser.add_argument(
        "--forecast-days",
        type=int,
        default=7,
        help="Горизонт прогнозирования в днях (по умолчанию: 7).",
    )
    parser.add_argument(
        "--output-excel",
        type=str,
        default=None,
        help="Имя выходного Excel-файла (по умолчанию: <CURRENCY>_forecast_report.xlsx).",
    )
    parser.add_argument(
        "--output-plot",
        type=str,
        default=None,
        help="Имя выходного PNG-файла с графиком (по умолчанию: <CURRENCY>_forecast_comparison.png).",
    )
    return parser.parse_args()


def resolve_currency_code(currency_input: str):
    """Определяет код валюты ЦБ РФ и отображаемое имя."""
    clean_val = currency_input.strip().upper()
    if clean_val in CURRENCY_CODES:
        return CURRENCY_CODES[clean_val], clean_val
    return clean_val, clean_val


def fetch_cbr_currency(
    val_nm_rq: str, date_from: str = "01.01.2025", date_to: str = None
) -> pd.DataFrame:
    """Парсинг исторических курсов валюты с сайта ЦБ РФ."""
    if date_to is None:
        date_to = datetime.now().strftime("%d.%m.%Y")

    logger.info(
        f"Запрос данных с сайта ЦБ РФ (код {val_nm_rq}) за период с {date_from} по {date_to}..."
    )
    url = "https://www.cbr.ru/currency_base/dynamics/"
    params = {
        "UniDbQuery.Posted": "True",
        "UniDbQuery.so": "1",
        "UniDbQuery.mode": "1",
        "UniDbQuery.VAL_NM_RQ": val_nm_rq,
        "UniDbQuery.From": date_from,
        "UniDbQuery.To": date_to,
    }
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

    try:
        response = requests.get(url, params=params, headers=headers, timeout=15)
        response.raise_for_status()
    except requests.RequestException as e:
        logger.error(f"Ошибка при выполнении HTTP-запроса к ЦБ РФ: {e}")
        raise

    soup = BeautifulSoup(response.text, "html.parser")
    table = soup.find("table", {"class": "data"})
    if not table:
        logger.error("Таблица с курсами валют не найдена на странице ЦБ РФ.")
        raise ValueError("Не удалось найти таблицу котировок. Проверьте код валюты и даты.")

    data = []
    for row in table.find_all("tr")[2:]:
        cols = row.find_all("td")
        if len(cols) == 3:
            date_str = cols[0].text.strip()
            nominal = int(cols[1].text.strip())
            rate = float(cols[2].text.strip().replace(",", "."))
            data.append({"Date": date_str, "Rate": rate / nominal})

    if not data:
        logger.error("Список полученных котировок пуст.")
        raise ValueError("Данные за указанный период отсутствуют.")

    df = pd.DataFrame(data)
    df["Date"] = pd.to_datetime(df["Date"], format="%d.%m.%Y")
    df = df.sort_values("Date").drop_duplicates("Date").reset_index(drop=True)

    # Заполняем пропуски (выходные и праздничные дни) методом forward-fill
    full_idx = pd.date_range(start=df["Date"].min(), end=df["Date"].max(), freq="D")
    df = df.set_index("Date").reindex(full_idx).ffill().reset_index()
    df.columns = ["Date", "Rate"]

    logger.info(
        f"Успешно загружено и обработано {len(df)} дней "
        f"(с {df['Date'].min().strftime('%d.%m.%Y')} по {df['Date'].max().strftime('%d.%m.%Y')})."
    )
    return df


def create_features(series: pd.Series, lags: int = 7) -> pd.DataFrame:
    """Создание лаговых признаков и скользящих статистик для ML-моделей."""
    df_feat = pd.DataFrame({"y": series})
    for lag in range(1, lags + 1):
        df_feat[f"lag_{lag}"] = df_feat["y"].shift(lag)
    df_feat["rolling_mean_7"] = df_feat["y"].shift(1).rolling(window=7).mean()
    df_feat["rolling_std_7"] = df_feat["y"].shift(1).rolling(window=7).std()
    return df_feat.dropna()


def recursive_ml_forecast(model, history: list, steps: int, lags: int = 7) -> np.ndarray:
    """Рекурсивное прогнозирование на несколько шагов вперед для ML-моделей."""
    preds = []
    curr_history = list(history)
    for _ in range(steps):
        row = {}
        for lag in range(1, lags + 1):
            row[f"lag_{lag}"] = curr_history[-lag]
        row["rolling_mean_7"] = np.mean(curr_history[-7:])
        row["rolling_std_7"] = np.std(curr_history[-7:], ddof=1)
        X_next = pd.DataFrame([row])
        next_val = model.predict(X_next)[0]
        preds.append(next_val)
        curr_history.append(next_val)
    return np.array(preds)


def evaluate_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    """Расчет метрик качества прогноза."""
    mae = mean_absolute_error(y_true, y_pred)
    rmse = np.sqrt(mean_squared_error(y_true, y_pred))
    mape = np.mean(np.abs((y_true - y_pred) / y_true)) * 100
    return {"MAE": mae, "RMSE": rmse, "MAPE (%)": mape}


def find_best_arima_order(
    series: pd.Series,
    p_values=(0, 1, 2, 3, 5),
    d_values=(0, 1, 2),
    q_values=(0, 1, 2, 3),
) -> tuple:
    """Автоматический подбор оптимальных параметров ARIMA(p, d, q) по критерию AIC."""
    logger.info("Запуск автоматического подбора параметров ARIMA(p, d, q) по критерию AIC...")
    best_aic = float("inf")
    best_order = (1, 1, 0)

    for order in itertools.product(p_values, d_values, q_values):
        if order == (0, 0, 0):
            continue
        try:
            model = ARIMA(series, order=order).fit()
            if model.aic < best_aic:
                best_aic = model.aic
                best_order = order
        except Exception:
            continue

    logger.info(f"Подобраны оптимальные параметры ARIMA{best_order} (AIC = {best_aic:.2f}).")
    return best_order


def save_to_excel(
    df: pd.DataFrame,
    results_df: pd.DataFrame,
    future_dates: pd.DatetimeIndex,
    future_forecast: np.ndarray,
    best_model_name: str,
    currency_label: str,
    plot_path: str,
    filename: str,
):
    """Сохранение истории, метрик моделей, прогноза и графика в Excel-файл."""
    logger.info(f"Формирование Excel-отчета '{filename}'...")

    forecast_df = pd.DataFrame(
        {
            "Дата": future_dates.strftime("%d.%m.%Y"),
            f"Прогноз {currency_label}/RUB ({best_model_name})": np.round(future_forecast, 4),
        }
    )

    metrics_export_df = results_df.reset_index().rename(columns={"index": "Модель"})
    metrics_export_df["MAE"] = metrics_export_df["MAE"].round(4)
    metrics_export_df["RMSE"] = metrics_export_df["RMSE"].round(4)
    metrics_export_df["MAPE (%)"] = metrics_export_df["MAPE (%)"].round(4)

    history_export_df = df.copy()
    history_export_df["Дата"] = history_export_df["Date"].dt.strftime("%d.%m.%Y")
    history_export_df = history_export_df[["Дата", "Rate"]].rename(
        columns={"Rate": f"Курс {currency_label}/RUB"}
    )

    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        forecast_df.to_excel(writer, sheet_name="Прогноз", index=False)
        metrics_export_df.to_excel(writer, sheet_name="Сравнение моделей", index=False)
        history_export_df.to_excel(writer, sheet_name="История курсов", index=False)

        for sheet_name in writer.sheets:
            worksheet = writer.sheets[sheet_name]
            for col in worksheet.columns:
                max_length = 0
                col_letter = col[0].column_letter
                for cell in col:
                    val = str(cell.value or "")
                    if len(val) > max_length:
                        max_length = len(val)
                worksheet.column_dimensions[col_letter].width = max_length + 4

    try:
        wb = openpyxl.load_workbook(filename)
        ws_forecast = wb["Прогноз"]
        img = XLImage(plot_path)
        img.width = 800
        img.height = 370
        ws_forecast.add_image(img, "E2")
        wb.save(filename)
        logger.info("График прогноза успешно вставлен на лист 'Прогноз' в Excel.")
    except Exception as e:
        logger.error(f"Не удалось вставить график в Excel: {e}")

    logger.info(f"Excel-отчет успешно сохранен в файл '{filename}'.")


def main():
    args = parse_args()
    val_nm_rq, currency_label = resolve_currency_code(args.currency)

    excel_filename = args.output_excel or f"{currency_label.lower()}_forecast_report.xlsx"
    plot_filename = args.output_plot or f"{currency_label.lower()}_forecast_comparison.png"

    logger.info(
        f"Запуск скрипта прогнозирования курса {currency_label}/RUB "
        f"(тест: {args.test_days} дн., прогноз: {args.forecast_days} дн.)."
    )

    # 1. Получение данных
    df = fetch_cbr_currency(
        val_nm_rq=val_nm_rq, date_from=args.date_from, date_to=args.date_to
    )

    if len(df) <= args.test_days + 14:
        logger.error("Недостаточно исторических данных для заданного тестового периода.")
        raise ValueError("Увеличьте диапазон дат или уменьшите параметр --test-days.")

    # 2. Разделение на обучающую и тестовую выборки
    test_days = args.test_days
    train_df = df.iloc[:-test_days].copy()
    test_df = df.iloc[-test_days:].copy()

    y_train = train_df["Rate"].values
    y_test = test_df["Rate"].values
    logger.info(
        f"Разделение выборки завершено: обучение = {len(train_df)} дн., тест = {len(test_df)} дн."
    )

    predictions = {}
    metrics = {}

    # Модель 1: Наивный прогноз
    logger.info("Обучение модели: Naive...")
    pred_naive = np.full(shape=test_days, fill_value=y_train[-1])
    predictions["Naive"] = pred_naive
    metrics["Naive"] = evaluate_metrics(y_test, pred_naive)

    # Модель 2: Экспоненциальное сглаживание Хольта-Винтерса
    logger.info("Обучение модели: Holt-Winters...")
    hw_model = ExponentialSmoothing(
        y_train, trend="add", seasonal=None, initialization_method="estimated"
    ).fit()
    pred_hw = hw_model.forecast(test_days)
    predictions["Holt-Winters"] = pred_hw
    metrics["Holt-Winters"] = evaluate_metrics(y_test, pred_hw)

    # Модель 3: Автоподбор параметров и обучение ARIMA
    best_arima_order = find_best_arima_order(train_df["Rate"])
    arima_label = f"ARIMA{best_arima_order}"
    logger.info(f"Обучение модели: {arima_label}...")
    arima_model = ARIMA(y_train, order=best_arima_order).fit()
    pred_arima = arima_model.forecast(steps=test_days)
    predictions[arima_label] = pred_arima
    metrics[arima_label] = evaluate_metrics(y_test, pred_arima)

    # Подготовка признаков для ML-моделей
    lags = 7
    train_feat = create_features(train_df["Rate"], lags=lags)
    X_train = train_feat.drop(columns=["y"])
    y_train_ml = train_feat["y"]

    # Модель 4: Линейная регрессия на лагах
    logger.info("Обучение модели: Linear Regression...")
    lr_model = LinearRegression()
    lr_model.fit(X_train, y_train_ml)
    pred_lr = recursive_ml_forecast(lr_model, y_train, steps=test_days, lags=lags)
    predictions["Linear Regression"] = pred_lr
    metrics["Linear Regression"] = evaluate_metrics(y_test, pred_lr)

    # Модель 5: Случайный лес (Random Forest)
    logger.info("Обучение модели: Random Forest...")
    rf_model = RandomForestRegressor(n_estimators=200, random_state=42)
    rf_model.fit(X_train, y_train_ml)
    pred_rf = recursive_ml_forecast(rf_model, y_train, steps=test_days, lags=lags)
    predictions["Random Forest"] = pred_rf
    metrics["Random Forest"] = evaluate_metrics(y_test, pred_rf)

    # 3. Сравнение моделей
    results_df = pd.DataFrame(metrics).T.sort_values("RMSE")
    logger.info("Сравнение точности моделей на тестовом периоде:" + results_df.to_string())

    # 4. Выбор лучшей модели и прогноз в будущее
    best_model_name = results_df.index[0]
    future_days = args.forecast_days
    full_y = df["Rate"].values
    logger.info(f"Лучшая модель по RMSE: {best_model_name}. Построение прогноза на {future_days} дн. вперед...")

    if best_model_name == "Naive":
        future_forecast = np.full(future_days, full_y[-1])
    elif best_model_name == "Holt-Winters":
        model_full = ExponentialSmoothing(
            full_y, trend="add", seasonal=None, initialization_method="estimated"
        ).fit()
        future_forecast = model_full.forecast(future_days)
    elif best_model_name == arima_label:
        model_full = ARIMA(full_y, order=best_arima_order).fit()
        future_forecast = model_full.forecast(steps=future_days)
    elif best_model_name == "Linear Regression":
        full_feat = create_features(df["Rate"], lags=lags)
        lr_full = LinearRegression().fit(full_feat.drop(columns=["y"]), full_feat["y"])
        future_forecast = recursive_ml_forecast(lr_full, full_y, steps=future_days, lags=lags)
    else:
        full_feat = create_features(df["Rate"], lags=lags)
        rf_full = RandomForestRegressor(n_estimators=200, random_state=42).fit(
            full_feat.drop(columns=["y"]), full_feat["y"]
        )
        future_forecast = recursive_ml_forecast(rf_full, full_y, steps=future_days, lags=lags)

    last_date = df["Date"].max()
    future_dates = pd.date_range(start=last_date + timedelta(days=1), periods=future_days, freq="D")

    forecast_summary = "".join(
        f"  {d.strftime('%d.%m.%Y')}: {val:.4f} руб."
        for d, val in zip(future_dates, future_forecast)
    )
    logger.info(f"Прогноз курса {currency_label}/RUB ({best_model_name}) на {future_days} дн.:{forecast_summary}")

    # 5. Визуализация результатов
    plt.figure(figsize=(13, 6))
    recent_df = df.iloc[-60:]
    plt.plot(recent_df["Date"], recent_df["Rate"], label="Фактический курс ЦБ", color="black", linewidth=2)

    for name, pred in predictions.items():
        plt.plot(test_df["Date"], pred, linestyle="--", label=f"Тест: {name}")

    plt.plot(
        future_dates,
        future_forecast,
        marker="o",
        color="red",
        linewidth=2,
        label=f"Прогноз на {future_days} дн. ({best_model_name})",
    )

    plt.title(f"Сравнение моделей и прогноз курса {currency_label}/RUB (ЦБ РФ)")
    plt.xlabel("Дата")
    plt.ylabel("Курс, руб.")
    plt.legend()
    plt.grid(True, alpha=0.3)
    plt.tight_layout()
    plt.savefig(plot_filename, dpi=150)
    logger.info(f"График сравнения и прогноза сохранен в файл '{plot_filename}'.")

    # 6. Сохранение результатов и графика в Excel
    save_to_excel(
        df=df,
        results_df=results_df,
        future_dates=future_dates,
        future_forecast=future_forecast,
        best_model_name=best_model_name,
        currency_label=currency_label,
        plot_path=plot_filename,
        filename=excel_filename,
    )


if __name__ == "__main__":
    main()
