"""
CDFW Fish Planting Schedule Scraper
Source: https://nrm.dfg.ca.gov/fishplants/
Strategy: Selenium to render the JS-driven page, click Export to download CSV,
          fall back to paginated table scraping if export fails.
"""

import os
import re
import time
import glob
import logging
import pandas as pd
from datetime import datetime, timedelta
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

URL = "https://nrm.dfg.ca.gov/fishplants/"
DOWNLOAD_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "raw")


def _build_driver(download_dir: str) -> webdriver.Chrome:
    os.makedirs(download_dir, exist_ok=True)
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1920,1080")
    options.add_experimental_option("prefs", {
        "download.default_directory": os.path.abspath(download_dir),
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": True,
    })
    return webdriver.Chrome(options=options)


def _wait_for_table(driver: webdriver.Chrome, timeout: int = 20) -> None:
    WebDriverWait(driver, timeout).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "table tbody tr"))
    )


def _sort_by_date_descending(driver: webdriver.Chrome) -> None:
    """
    Click the 'Week of Plant' column header until page 1 shows the newest dates.
    Checks aria-sort or the first row's date after each click to confirm direction.
    """
    try:
        _wait_for_table(driver)
        headers = driver.find_elements(By.CSS_SELECTOR, "table thead th")
        week_th = next((th for th in headers if "week" in th.text.lower()), None)
        if not week_th:
            log.warning("Could not find 'Week of Plant' header.")
            return

        for attempt in range(3):
            driver.execute_script("arguments[0].click();", week_th)
            time.sleep(2)

            # Read the first row's date to check sort direction
            try:
                first_cell = driver.find_element(By.CSS_SELECTOR, "table tbody tr:first-child td:first-child")
                first_date = _parse_week_start(first_cell.text)
                today = datetime.now()
                if first_date and (today - first_date).days < 30:
                    log.info(f"Sorted descending (newest first). First row: {first_date.date()}")
                    return
                log.info(f"Attempt {attempt+1}: first row date {first_date} — not yet descending, clicking again.")
            except Exception:
                pass

        log.warning("Could not confirm descending sort. Falling back to last-page navigation.")
        _jump_to_last_page(driver)
    except Exception as e:
        log.warning(f"Could not sort table: {e}")


def _jump_to_last_page(driver: webdriver.Chrome) -> None:
    """Navigate directly to the last page so we start from the most recent data."""
    try:
        last_btn = driver.find_element(By.XPATH,
            "//a[contains(text(),'Last') or contains(text(),'»»') or contains(text(),'>>')]"
            " | //a[@aria-label='Last page'] | //li[contains(@class,'last')]/a"
        )
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", last_btn)
        driver.execute_script("arguments[0].click();", last_btn)
        time.sleep(2)
        log.info("Jumped to last page.")
    except NoSuchElementException:
        log.warning("No 'Last' page button found.")


def _click_export(driver: webdriver.Chrome, download_dir: str, timeout: int = 30) -> str | None:
    """Click the Export button and wait for the file to download. Returns file path or None."""
    try:
        export_btn = WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable((By.XPATH,
                "//*[contains(translate(text(),'EXPORT','export'),'export') or "
                "contains(translate(@value,'EXPORT','export'),'export') or "
                "contains(translate(@id,'EXPORT','export'),'export')]"
            ))
        )
        before = set(glob.glob(os.path.join(download_dir, "*.csv")) +
                     glob.glob(os.path.join(download_dir, "*.xls*")))
        export_btn.click()
        log.info("Clicked export button, waiting for download...")

        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(1)
            after = set(glob.glob(os.path.join(download_dir, "*.csv")) +
                        glob.glob(os.path.join(download_dir, "*.xls*")))
            new_files = after - before
            if new_files:
                path = list(new_files)[0]
                log.info(f"Downloaded: {path}")
                return path

        log.warning("Export button clicked but no file appeared within timeout.")
        return None
    except TimeoutException:
        log.warning("Export button not found.")
        return None


def _parse_week_start(week_str: str) -> datetime | None:
    """Extract the start date from a 'M/D/YYYY-M/D/YYYY' week string."""
    match = re.match(r"(\d{1,2}/\d{1,2}/\d{4})", week_str.strip())
    if match:
        try:
            return datetime.strptime(match.group(1), "%m/%d/%Y")
        except ValueError:
            pass
    return None


def _scrape_table(driver: webdriver.Chrome, cutoff_date: datetime) -> pd.DataFrame:
    """
    Scrape the visible table (assumes sorted newest-first after _sort_by_date_descending).
    Stops paginating once the oldest row on a page falls before cutoff_date.
    """
    rows = []
    page = 1
    headers = None

    while True:
        _wait_for_table(driver)
        table = driver.find_element(By.CSS_SELECTOR, "table")

        if headers is None:
            headers = [th.text.strip() for th in table.find_elements(By.CSS_SELECTOR, "thead th")]
            if not headers:
                headers = ["week_of_plant", "water_name", "county", "species"]

        page_dates = []
        page_rows = []
        for tr in table.find_elements(By.CSS_SELECTOR, "tbody tr"):
            cells = [td.text.strip() for td in tr.find_elements(By.CSS_SELECTOR, "td")]
            if not cells:
                continue
            row = dict(zip(headers, cells))
            week_col = next((row[h] for h in headers if "week" in h.lower()), "")
            row_date = _parse_week_start(week_col)
            if row_date:
                page_dates.append(row_date)
                if row_date >= cutoff_date:
                    rows.append(row)
            else:
                rows.append(row)  # keep rows we can't date-parse
            page_rows.append(row)

        oldest_on_page = min(page_dates) if page_dates else None
        newest_on_page = max(page_dates) if page_dates else None
        log.info(
            f"Page {page}: total kept {len(rows)} | "
            f"range: {oldest_on_page.date() if oldest_on_page else '?'} → "
            f"{newest_on_page.date() if newest_on_page else '?'}"
        )

        # Stop once the oldest row on this page is before the cutoff
        if oldest_on_page and oldest_on_page < cutoff_date:
            log.info(f"Reached cutoff ({cutoff_date.date()}). Stopping.")
            break

        try:
            next_btn = driver.find_element(By.XPATH,
                "//a[contains(text(),'Next') or contains(text(),'›') or contains(text(),'»')"
                " or contains(text(),'next')] | //button[contains(text(),'Next')]"
                " | //li[contains(@class,'next')]/a | //a[@aria-label='Next page']"
            )
            classes = next_btn.get_attribute("class") or ""
            aria = next_btn.get_attribute("aria-disabled") or ""
            if "disabled" in classes or aria == "true":
                break
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", next_btn)
            time.sleep(0.5)
            driver.execute_script("arguments[0].click();", next_btn)
            time.sleep(2)
            page += 1
        except NoSuchElementException:
            break

    return pd.DataFrame(rows)


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Standardize column names and types."""
    if df.empty:
        return df
    df.columns = (
        df.columns.str.strip()
                  .str.lower()
                  .str.replace(r"[\s/]+", "_", regex=True)
                  .str.replace(r"[^a-z0-9_]", "", regex=True)
    )

    col_map = {
        "week_of_plant": "week_of_plant",
        "week": "week_of_plant",
        "water_name": "water_name",
        "water": "water_name",
        "counties": "county",
        "county": "county",
        "species": "species",
    }
    df = df.rename(columns={c: col_map[c] for c in df.columns if c in col_map})

    if "water_name" in df.columns:
        df["water_name"] = (
            df["water_name"]
            .str.split("\n").str[0]          # drop embedded newlines + map link text
            .str.strip()
        )

    df["scraped_at"] = datetime.now(tz=None).isoformat()
    return df


def scrape(download_dir: str = DOWNLOAD_DIR, lookback_days: int = 90) -> pd.DataFrame:
    """
    Main entry point. Returns a cleaned DataFrame of CDFW stocking records.
    Tries CSV export first; falls back to table scraping.

    Args:
        lookback_days: How many days back to scrape. Default 90 (3 months).
    """
    cutoff_date = datetime.now() - timedelta(days=lookback_days)
    log.info(f"Cutoff date: {cutoff_date.date()} ({lookback_days} days back)")

    os.makedirs(download_dir, exist_ok=True)
    driver = _build_driver(download_dir)

    try:
        log.info(f"Loading {URL}")
        driver.get(URL)
        time.sleep(3)  # allow JS to render

        _sort_by_date_descending(driver)

        # --- Strategy 1: Export button ---
        csv_path = _click_export(driver, download_dir)
        if csv_path:
            if csv_path.endswith(".csv"):
                df = pd.read_csv(csv_path)
            else:
                df = pd.read_excel(csv_path)
            log.info(f"Loaded {len(df)} rows from exported file.")
        else:
            # --- Strategy 2: Scrape table directly ---
            log.info("Falling back to table scraping.")
            df = _scrape_table(driver, cutoff_date)
            log.info(f"Scraped {len(df)} rows from table.")

    finally:
        driver.quit()

    df = _normalize(df)
    return df


def save(df: pd.DataFrame, output_dir: str = DOWNLOAD_DIR) -> str:
    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(output_dir, f"cdfw_stocking_{timestamp}.csv")
    df.to_csv(path, index=False)
    log.info(f"Saved {len(df)} rows to {path}")
    return path


if __name__ == "__main__":
    df = scrape(lookback_days=60)
    print(df.head(10))
    print(f"\nTotal records: {len(df)}")
    if not df.empty and "week_of_plant" in df.columns:
        print(f"Date range: {df['week_of_plant'].min()} to {df['week_of_plant'].max()}")
    if not df.empty:
        save(df)

