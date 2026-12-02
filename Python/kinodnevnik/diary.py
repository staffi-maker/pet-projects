import argparse
import sqlite3
from datetime import date
from pathlib import Path


def clean(value):
    value = value.strip()
    if not value:
        raise argparse.ArgumentTypeError("Введите непустой текст")
    return value


def day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value and parsed <= date.today():
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Нужна дата в формате ГГГГ-ММ-ДД, не позднее сегодня")


def parse_period(value):
    if len(value) == 4 and value.isascii() and value.isdigit() and int(value) > 0:
        return value
    try:
        if date.fromisoformat(value + "-01").isoformat()[:7] == value:
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Введите год (ГГГГ) или месяц (ГГГГ-ММ)")


def report(db, period):
    print(f"Отчёт за {period}")
    count = db.execute("""
        SELECT COUNT(DISTINCT film_id) FROM watches WHERE day LIKE ?
    """, (period + "-%",)).fetchone()[0]
    print(f"Разных фильмов: {count}")
    # Просмотр считается повторным, даже если первый был в прошлом месяце.
    repeats = db.execute("""
        SELECT f.title, COUNT(*) FROM watches w JOIN films f ON f.id = w.film_id
        WHERE w.day LIKE ? AND EXISTS (
            SELECT 1 FROM watches p WHERE p.film_id = w.film_id
            AND (p.day, p.id) < (w.day, w.id))
        GROUP BY f.id ORDER BY COUNT(*) DESC, f.title
    """, (period + "-%",)).fetchall()
    print("Повторные просмотры:", ", ".join(f"{t} ({n})" for t, n in repeats) or "нет")
    rows = db.execute("""
        SELECT genre, COUNT(*) FROM watches JOIN films ON films.id = film_id
        WHERE day LIKE ? GROUP BY genre ORDER BY COUNT(*) DESC, genre
    """, (period + "-%",)).fetchall()
    print("Чаще всего смотрели:", ", ".join(f"{g} ({n})" for g,n in rows if n == rows[0][1]) or "нет просмотров")
    scores = db.execute("""
        SELECT genre, AVG(rating), COUNT(rating) FROM watches JOIN films ON films.id = film_id
        WHERE day LIKE ? GROUP BY genre HAVING COUNT(rating) >= 3
        ORDER BY AVG(rating) DESC, genre
    """, (period + "-%",)).fetchall()
    print("Лучшая средняя оценка:", ", ".join(
        f"{g} ({avg:.2f} из 10, оценок: {n})" for g,avg,n in scores if avg == scores[0][1]
    ) or "нет жанров с тремя оценками")


def list_films(db, period):
    rows = db.execute("""
        SELECT f.id, f.title, w.day, w.rating
        FROM watches w JOIN films f ON f.id = w.film_id
        WHERE w.day LIKE ?
        ORDER BY f.title, f.id, w.day, w.id
    """, (period + "-%",))
    films = {}
    for film_id, title, watched, rating in rows:
        score = "без оценки" if rating is None else f"{rating}/10"
        films.setdefault((film_id, title), []).append(f"{watched} ({score})")
    print(f"Фильмы за {period}")
    if not films:
        print("За этот период просмотров нет")
    for (_, title), views in films.items():
        print(f"{title} — просмотров: {len(views)} — {', '.join(views)}")


def run(db, args):
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS films (
            id INTEGER PRIMARY KEY, title TEXT NOT NULL, genre TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS watches (
            id INTEGER PRIMARY KEY, film_id INTEGER NOT NULL REFERENCES films(id),
            day TEXT NOT NULL, rating INTEGER CHECK(rating BETWEEN 1 AND 10));
    """)
    if args.command == "demo":
        db.executemany("INSERT INTO films(title, genre) VALUES (?, ?)", [
            ("День сурка", "комедия"), ("Маска", "комедия"), ("Прибытие", "фантастика"),
            ("Контакт", "фантастика"), ("Луна 2112", "фантастика")])
        db.executemany("INSERT INTO watches(film_id, day, rating) VALUES (?, ?, ?)", [
            (1, "2024-02-01", 7), (2, "2024-02-03", 6), (1, "2024-02-08", 8),
            (2, "2024-02-10", None), (3, "2024-02-12", 10), (4, "2024-02-15", 9),
            (5, "2024-02-22", 8)])
        report(db, "2024-02")
    elif args.command == "add":
        db.execute("BEGIN IMMEDIATE")
        films = db.execute("SELECT id, title, genre FROM films ORDER BY id")
        for film_id, title, genre in films:
            if title.casefold() == args.title.casefold() and genre.casefold() == args.genre.casefold():
                print(f"Фильм «{title}» уже есть, ID {film_id}")
                return
        row = db.execute("INSERT INTO films(title, genre) VALUES (?, ?)",
                         (args.title, args.genre.casefold()))
        print(f"Добавлен фильм «{args.title}», ID {row.lastrowid}")
    elif args.command == "watch":
        if not db.execute("SELECT id FROM films WHERE id = ?", (args.id,)).fetchone():
            raise ValueError("Фильм с таким ID не найден")
        db.execute("INSERT INTO watches(film_id, day, rating) VALUES (?, ?, ?)",
                   (args.id, args.date, args.rating))
        print("Просмотр записан")
    elif args.command == "history":
        rows = db.execute("""
            WITH ordered AS (
                SELECT film_id, day,
                    COUNT(*) OVER timeline AS total,
                    GROUP_CONCAT(COALESCE(rating || '/10', 'без оценки'), ', ')
                        OVER timeline AS scores,
                    ROW_NUMBER() OVER (
                        PARTITION BY film_id ORDER BY day DESC, id DESC
                    ) AS newest
                FROM watches
                WINDOW timeline AS (
                    PARTITION BY film_id ORDER BY day, id
                    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                )
            )
            SELECT f.title, f.genre, o.day, o.total, o.scores
            FROM ordered o JOIN films f ON f.id = o.film_id
            WHERE o.newest = 1
            ORDER BY o.day DESC, f.title, f.id
        """).fetchall()
        if not rows:
            print("История пока пуста")
        for title, genre, latest, count, scores in rows:
            print(f"{title} ({genre}) — просмотров: {count}, последний: {latest}, оценки: {scores}")
    elif args.command == "films":
        list_films(db, args.period)
    else:
        report(db, args.period)


def main():
    parser = argparse.ArgumentParser(description="Кинодневник")
    parser.add_argument("--db", default=Path(__file__).with_name("diary.sqlite3"),
                        help="путь к личной базе")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="добавить фильм")
    add.add_argument("title", type=clean)
    add.add_argument("genre", type=clean)
    watch = commands.add_parser("watch", help="записать просмотр по ID фильма")
    watch.add_argument("id", type=int)
    watch.add_argument("--date", type=day, default=date.today().isoformat())
    watch.add_argument("--rating", type=int, choices=range(1, 11))
    commands.add_parser("history", help="показать фильмы, число просмотров и все оценки")
    stats = commands.add_parser("report", help="показать отчёт за месяц или год")
    stats.add_argument("period", type=parse_period, nargs="?", default=date.today().isoformat()[:7])
    films = commands.add_parser("films", help="фильмы и оценки за месяц или год")
    films.add_argument("period", type=parse_period, metavar="ГГГГ[-ММ]")
    commands.add_parser("demo", help="показать пример отчёта")
    args = parser.parse_args()
    try:
        db = sqlite3.connect(":memory:" if args.command == "demo" else args.db)
        try:
            with db:
                run(db, args)
        finally:
            db.close()
    except (sqlite3.Error, ValueError) as error:
        parser.exit(1, f"Ошибка: {error}\n")


if __name__ == "__main__":
    main()
