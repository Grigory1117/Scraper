
# ============================================================
# Looker Studio Scraper
# ============================================================
import sys
import json
import subprocess

import pandas as pd


# ============================================================
# 1. 基本設定
# ============================================================

REPORT_URL = (
    "https://datastudio.google.com/reporting/"
    "adceb0ca-c399-4ea6-95c6-4e503f555f2e/page/p_defmfr2c0c"
)

CSV_OUTPUT = "polycarbonate.csv"

WAIT_TIME = 25000


# ============================================================
# 2. 欄位名稱對照
# ============================================================

COLUMN_MAPPING = {

    "qt_k6pfolgf1c": "Time Series",

    "qt_ajlfolgf1c": "U.S.A. actual",
    "qt_bjlfolgf1c": "U.S.A. outlook",

    "qt_cjlfolgf1c": "China/NEA actual",
    "qt_5amfolgf1c": "China/NEA outlook",

    "qt_6amfolgf1c": "Europe actual",
    "qt_7amfolgf1c": "Europe outlook",

    "qt_8amfolgf1c": "SE Asia actual",
    "qt_9amfolgf1c": "SE Asia outlook",

    "qt_22mfolgf1c": "Middle East actual",
    "qt_32mfolgf1c": "Middle East outlook",

    "qt_42mfolgf1c": "LATAM actual",
    "qt_52mfolgf1c": "LATAM outlook",

    "qt_62mfolgf1c": "Africa actual",
    "qt_72mfolgf1c": "Africa outlook",

    "qt_82mfolgf1c": "India actual",
    "qt_1unfolgf1c": "India outlook",

    "qt_2unfolgf1c": "Global actual",
    "qt_3unfolgf1c": "Global outlook",
}

EXPECTED_COLUMNS = list(COLUMN_MAPPING.keys())


# ============================================================
# 3. 獨立 Python 子程序
#
# Playwright 在獨立程序執行
# Response 直接存在記憶體
# 只將解析成功的 JSON 傳回主程序
# ============================================================

SCRAPER_CODE = r'''
import sys
import json
from playwright.sync_api import sync_playwright


REPORT_URL = sys.argv[1]
WAIT_TIME = int(sys.argv[2])

latest_payload = None
response_count = 0


def main():
    global latest_payload
    global response_count

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )

        try:
            page = browser.new_page(
                viewport={
                    "width": 1440,
                    "height": 1200,
                }
            )

            # --------------------------------------------
            # 攔截 Looker Studio Response
            # --------------------------------------------

            def on_response(response):
                global latest_payload
                global response_count

                if "batchedDataV2" not in response.url:
                    return

                try:

                    body = response.body()
                    text = body.decode("utf-8")

                    # 移除 XSSI 前綴
                    json_start = text.find("{")

                    if json_start == -1:
                        return

                    payload = json.loads(
                        text[json_start:]
                    )

                    if not payload.get("dataResponse"):
                        return

                    latest_payload = payload
                    response_count += 1

                    print(
                        "成功取得資料 Response",
                        response_count,
                        file=sys.stderr,
                        flush=True,
                    )

                except Exception as e:
                    print(
                        "Response 解析失敗:",
                        repr(e),
                        file=sys.stderr,
                        flush=True,
                    )
            page.on("response", on_response)

            # --------------------------------------------
            # 載入報表
            # --------------------------------------------
            print(
                "正在載入 Looker Studio...",
                file=sys.stderr,
                flush=True,
            )
            page.goto(
                REPORT_URL,
                wait_until="domcontentloaded",
                timeout=120000,
            )
            print(
                "等待報表資料載入...",
                file=sys.stderr,
                flush=True,
            )
            page.wait_for_timeout(WAIT_TIME)

        finally:
            browser.close()

    # --------------------------------------------
    # 檢查結果
    # --------------------------------------------

    if latest_payload is None:
        raise RuntimeError(
            "沒有取得有效的 batchedDataV2 JSON。"
            "請確認報表是否公開或需要登入。"
        )
    # 只透過 stdout 傳回 JSON
    # 其他執行訊息全部輸出到 stderr

    sys.stdout.write(
        json.dumps(
            latest_payload,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
'''


# ============================================================
# 4. 執行爬蟲
# ============================================================

def capture_lookerstudio_data():
    print("\n========== 開始擷取資料 ==========")
    command = [
        sys.executable,
        "-c",
        SCRAPER_CODE,
        REPORT_URL,
        str(WAIT_TIME),
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )

    if result.stderr:
        print(result.stderr)

    if result.returncode != 0:
        raise RuntimeError(
            "Playwright 執行失敗：\n"
            + result.stderr
        )

    try:
        payload = json.loads(result.stdout)

    except json.JSONDecodeError as e:
        raise ValueError(
            "無法解析子程序傳回的 JSON。"
        ) from e

    print("資料擷取成功！")
    print(
        "dataResponse 數量:",
        len(payload.get("dataResponse", [])),
    )
    return payload


# ============================================================
# 5. 解壓縮 Looker Studio 欄位
# ============================================================

def unpack_looker_column(column_data, total_count):
    null_indices = set(
        column_data.get("nullIndex", [])
    )

    possible_types = [
        "dateColumn",
        "doubleColumn",
        "intColumn",
        "longColumn",
        "stringColumn",
        "boolColumn",
        "timestampColumn",
    ]
    values = None

    for value_type in possible_types:
        if value_type in column_data:
            values = column_data[value_type].get(
                "values", []
            )
            break

    # 全部為空值
    if values is None:
        return [None] * total_count
    restored = []
    value_pointer = 0

    for row_index in range(total_count):
        if row_index in null_indices:
            restored.append(None)
        elif value_pointer < len(values):
            restored.append(
                values[value_pointer]
            )
            value_pointer += 1
        else:
            restored.append(None)
    return restored


# ============================================================
# 6. JSON 轉換 DataFrame
# ============================================================

def looker_to_dataframe(
    payload,
    response_index=0,
    subset_index=0,
):

    try:
        table_dataset = (
            payload["dataResponse"][response_index]
            ["dataSubset"][subset_index]
            ["dataset"]["tableDataset"]
        )

    except (KeyError, IndexError, TypeError) as e:
        raise ValueError(
            "找不到 tableDataset，請確認 JSON 結構。"
        ) from e

    total_count = table_dataset["totalCount"]
    column_info = table_dataset["columnInfo"]
    columns = table_dataset["column"]
    
    if len(column_info) != len(columns):
        raise ValueError(
            "columnInfo 與 column 數量不一致。"
        )
    data = {}

    for i, column_data in enumerate(columns):
        internal_name = column_info[i].get(
            "name",
            f"column_{i}",
        )
        data[internal_name] = unpack_looker_column(
            column_data,
            total_count,
        )

    return pd.DataFrame(data)


# ============================================================
# 7. 清理資料
# ============================================================

def clean_dataframe(df_raw):
    print("\n========== 原始資料 ==========")
    print("資料維度:", df_raw.shape)
    print("原始欄位:")
    print(df_raw.columns.tolist())

    # 檢查缺少欄位
    missing_columns = [
        col
        for col in EXPECTED_COLUMNS
        if col not in df_raw.columns
    ]

    if missing_columns:
        print("\n警告：缺少以下欄位:")
        print(missing_columns)

    # 選取存在的欄位
    available_columns = [
        col
        for col in EXPECTED_COLUMNS
        if col in df_raw.columns
    ]

    if not available_columns:

        raise ValueError(
            "沒有找到預期的資料欄位。"
        )

    df = df_raw[available_columns].copy()

    # 欄位重新命名
    df = df.rename(
        columns=COLUMN_MAPPING
    )

    # 移除整列空值
    df = df.dropna(
        how="all"
    ).reset_index(drop=True)

    # 日期轉換
    if "Time Series" not in df.columns:

        raise ValueError(
            "找不到 Time Series 欄位。"
        )

    df["Time Series"] = pd.to_datetime(
        df["Time Series"],
        errors="coerce",
    )

    # 數值轉換
    value_columns = [
        col
        for col in df.columns
        if col != "Time Series"
    ]

    for col in value_columns:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce",
        )

    # 排除無日期資料
    df = (
        df.dropna(
            subset=["Time Series"]
        )
        .sort_values("Time Series")
        .reset_index(drop=True)
    )

    print("\n========== 清理後資料 ==========")
    print("資料維度:", df.shape)

    if not df.empty:
        print(
            "資料期間:",
            df["Time Series"].min().strftime("%Y-%m"),
            "~",
            df["Time Series"].max().strftime("%Y-%m"),
        )
    print("\n資料預覽:")
    print(df.head(12))
    return df


# ============================================================
# 8. 輸出最終 CSV
# ============================================================

def export_csv(df):
    df.to_csv(
        CSV_OUTPUT,
        index=False,
        encoding="utf-8-sig",
    )

    print("\n========== CSV 輸出成功 ==========")
    print("檔案名稱:", CSV_OUTPUT)
    print("資料筆數:", len(df))
    print("欄位數量:", len(df.columns))


# ============================================================
# 9. 主程式
# ============================================================

def main():
    print("=" * 60)
    print("Looker Studio Data Scraper")
    print("=" * 60)

    # Step 1：擷取資料
    payload = capture_lookerstudio_data()

    # Step 2：JSON 轉 DataFrame
    df_raw = looker_to_dataframe(
        payload,
        response_index=0,
        subset_index=0,
    )

    # Step 3：清理資料
    df = clean_dataframe(df_raw)

    # Step 4：輸出 CSV
    export_csv(df)
    print("\n所有程序執行完成！")
    return df


# ============================================================
# 10. Jupyter 執行入口
# ============================================================
df = main()

# 顯示最終資料
print(df)

# ============================================================
# END
# ============================================================
