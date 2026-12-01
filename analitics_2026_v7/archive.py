"""
archive.py: архив в SQLite (файл common.DB_FILE, имя trends_v17.db сохранено ради совместимости со старым архивом).

Таблицы: articles (GDELT), gdelt_timeline (динамика GDELT), news_rss (Google News), wiki_views (просмотры Wikipedia).
init_database создаёт папки data и reports и таблицы, а старую базу мягко достраивает недостающими колонками.
Источники сами в базу не пишут: им нужны функции записи, их даёт callbacks() (main.py кладёт их в ctx.config):
  "archive"          -> save_news(records, topic, query, collected)       Google News, возвращает число новых записей
  "archive_articles" -> save_articles(records, topic, query, collected)   GDELT ArtList, возвращает число новых записей
  "archive_timeline" -> save_timeline(topic, query, rows)                 строки {metric, date, value}
  "archive_views"    -> save_wiki_views(topic, title, points)             точки {date, views}
Записи публикаций не дублируются (INSERT OR IGNORE по id, теме и запросу), точки рядов перезаписываются.
Путь к базе берётся из common.DB_FILE в момент вызова или передаётся явно (db_file=...).
Поведение совпадает с v20 (tests/test_archive.py сверяет содержимое базы).
"""

import sqlite3

from contextlib import contextmanager

import common
from common import make_id


@contextmanager
def _connect(db_file=None):
    """Соединение с коммитом и обязательным закрытием (в v20 соединение после записи оставалось открытым,
    на Windows это держит файл базы занятым)."""
    db = sqlite3.connect(db_file or common.DB_FILE)
    try:
        yield db
        db.commit()
    finally:
        db.close()


def init_database(db_file=None):
    common.DATA_DIR.mkdir(parents=True, exist_ok=True)
    common.REPORT_DIR.mkdir(parents=True, exist_ok=True)

    with _connect(db_file) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS articles (
                id TEXT, topic TEXT, query TEXT, title TEXT, title_norm TEXT,
                url TEXT, domain TEXT, seen TEXT, language TEXT, country TEXT,
                source TEXT, collected TEXT,
                PRIMARY KEY (id, topic, query)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS gdelt_timeline (
                topic TEXT, query TEXT, metric TEXT, date TEXT, value REAL,
                PRIMARY KEY (topic, query, metric, date)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS news_rss (
                id TEXT, topic TEXT, query TEXT, title TEXT, title_norm TEXT,
                link TEXT, source TEXT, published TEXT, description TEXT,
                collected TEXT,
                PRIMARY KEY (id, topic, query)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS wiki_views (
                topic TEXT, article TEXT, date TEXT, views INTEGER,
                PRIMARY KEY (topic, article, date)
            )
        """)

        # Мягкая миграция старой базы.
        migrations = {
            "articles": {"title_norm": "TEXT"},
            "news_rss": {"title_norm": "TEXT", "description": "TEXT"},
        }
        for table, columns_to_add in migrations.items():
            existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            for column, sql_type in columns_to_add.items():
                if column not in existing:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")


def save_articles(records, topic, query, collected, db_file=None):
    """Статьи GDELT (записи с title, title_norm, url, domain, seen, language, country). Возвращает число новых."""
    inserted = 0
    with _connect(db_file) as db:
        for record in records:
            cur = db.execute("""
                INSERT OR IGNORE INTO articles
                (id, topic, query, title, title_norm, url, domain, seen,
                 language, country, source, collected)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                make_id(record["url"], record["title"]), topic, query, record["title"],
                record["title_norm"], record["url"], record["domain"],
                record["seen"], record["language"], record["country"],
                "GDELT", collected,
            ))
            inserted += cur.rowcount
    return inserted


def save_news(records, topic, query, collected, db_file=None):
    """Публикации Google News (записи с id, title, title_norm, link, source, published, description).
    Возвращает число новых."""
    inserted = 0
    with _connect(db_file) as db:
        for r in records:
            cur = db.execute("""
                INSERT OR IGNORE INTO news_rss
                (id, topic, query, title, title_norm, link, source,
                 published, description, collected)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                r["id"], topic, query, r["title"], r["title_norm"],
                r["link"], r["source"], r["published"], r["description"], collected,
            ))
            inserted += cur.rowcount
    return inserted


def save_timeline(topic, query, rows, db_file=None):
    """Точки динамики GDELT: строки {metric, date, value}."""
    with _connect(db_file) as db:
        db.executemany("""
            INSERT OR REPLACE INTO gdelt_timeline
            (topic, query, metric, date, value) VALUES (?, ?, ?, ?, ?)
        """, [(topic, query, r["metric"], r["date"], r["value"]) for r in rows])


def save_wiki_views(topic, title, points, db_file=None):
    """Просмотры статьи Wikipedia по дням: точки {date, views}."""
    with _connect(db_file) as db:
        for point in points:
            db.execute("""
                INSERT OR REPLACE INTO wiki_views (topic, article, date, views)
                VALUES (?, ?, ?, ?)
            """, (topic, title, point["date"], point["views"]))


def callbacks(db_file=None):
    """Функции записи для источников (ключи ctx.config, см. описание модуля)."""
    return {
        "archive": lambda records, topic, query, collected: save_news(records, topic, query, collected, db_file),
        "archive_articles": lambda records, topic, query, collected: save_articles(records, topic, query, collected, db_file),
        "archive_timeline": lambda topic, query, rows: save_timeline(topic, query, rows, db_file),
        "archive_views": lambda topic, title, points: save_wiki_views(topic, title, points, db_file),
    }
