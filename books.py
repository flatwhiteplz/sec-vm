#!/usr/bin/env python3
"""Turn a folder of EPUBs into a small, searchable library, and read from it.

  books.py list                       all books
  books.py toc BOOK [CHAPTER]         chapters of a book, or sections of a chapter
  books.py search WORDS [-b BOOK] [-n N]
  books.py read ID [PAGE]             one section, e.g. pentesting-apis:4.6
  books.py build EPUB_DIR OUT_DIR     (re)create the library
"""
import argparse, pathlib, posixpath, re, shutil, sqlite3, sys, zipfile
import xml.etree.ElementTree as ET
from urllib.parse import unquote

HERE = pathlib.Path(__file__).resolve().parent
PAGE = 6000  # characters per page of `read`, to suit a small context window

# ---------------------------------------------------------------- conversion

SKIP_FILE = re.compile(r"cover|toc|nav|index|_fm|title_page|preface|back_?matter|_bm_|"
                       r"other_book|copyright|(part|section)_?\d", re.I)
AUX = re.compile(r"^(technical requirements|summary|questions|exercises?|further reading|answers|"
                 r"join our community.*|learn more on discord.*|get this book.*)$", re.I)
CODE = re.compile(r"ource-code|sou ce-code|console|programlisting")
CAPTION = re.compile(r"caption|figref|figurelabel", re.I)
CALLOUT = re.compile(r"^(note|tip|warning|try it!?|common myth|hack steps?)$", re.I)
FRONT = re.compile(r"^(why subscribe|introduction$|foreword$|preface$)", re.I)
BLOCKS = {"p", "div", "section", "ul", "ol", "li", "pre", "table", "blockquote", "figure",
          "aside", "header", "article", "main", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "body", "dl", "dt", "dd"}
STOP = set("a an and are as at be by can do does for from how i in into is it of on or that "
           "the this to use using vs was what when where which why with you your".split())


def tag(el):
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def clean(s):
    return re.sub("[\u00ad\u200b\ufeff]", "", s).replace("\u00a0", " ")


def squash(s):
    return re.sub(r"\s+", " ", clean(s)).strip()


def raw(el):
    out = el.text or ""
    for c in el:
        out += "\n" if tag(c) == "br" else raw(c)
        out += c.tail or ""
    return out


def inline(el):
    t, cls = tag(el), el.get("class", "")
    if t in ("code", "tt") or "source-inline" in cls or "inlinecode" in cls.lower():
        # Keep edge spaces, but outside the backticks.
        s = re.sub(r"\s+", " ", clean(raw(el)))
        core = s.strip()
        return s.replace(core, f"`{core}`", 1) if core and "`" not in core else s
    if t == "br":
        return " "
    return (el.text or "") + "".join(inline(c) + (c.tail or "") for c in el)


class Page:
    """Flattens one XHTML file to a list of (kind, text) blocks."""

    def __init__(self):
        self.out = []

    def add(self, kind, text):
        if kind == "code":
            text = clean(text).strip("\n").rstrip()
            if text and self.out and self.out[-1][0] == "code":
                self.out[-1] = ("code", self.out[-1][1] + "\n" + text)
                return
        else:
            text = squash(text).replace("``", "")  # rejoin code split across tags
        if text:
            self.out.append((kind, text))

    def walk(self, el, prefix="", boxed=False):
        t, cls = tag(el), el.get("class", "")
        if t in ("script", "style", "svg") or cls == "hidden":
            return
        if re.fullmatch("h[1-6]", t):
            text = inline(el)
            # Box titles belong to the section around them, not to a new one.
            if boxed or CALLOUT.match(squash(text)):
                return self.add("p", f"{squash(text)}:")
            return self.add(t, text)
        boxed = boxed or t == "aside"
        if t == "pre" or (t == "p" and CODE.search(cls)):
            self.add("code", raw(el))
            # adjacent <pre> are separate listings; adjacent code <p> are lines of one
            return self.out.append(("end", "")) if t == "pre" else None
        if t == "table":
            for row in el.iter():
                if tag(row) == "tr":
                    cells = [squash(inline(c)).replace("|", "\\|") for c in row]
                    self.add("row", "| " + " | ".join(cells) + " |")
            return
        if t == "p" and CAPTION.search(cls):
            return self.add("p", f"[{squash(inline(el))}]")
        # Generic container: inline runs become paragraphs, block children recurse.
        ordered = t == "ol"
        n = int(el.get("start") or 1) if ordered else 0
        lead, buf = prefix, el.text or ""

        def flush():
            nonlocal lead, buf
            if squash(buf):
                self.add("li" if lead else "p", lead + buf)
                lead = ""
            buf = ""

        for c in el:
            if tag(c) in BLOCKS:
                flush()
                if tag(c) == "li":
                    self.walk(c, f"{n}. " if ordered else "- ", boxed)
                    n += 1
                else:
                    before = len(self.out)
                    self.walk(c, lead if tag(c) in ("p", "div") else "", boxed)
                    if len(self.out) > before:
                        lead = ""
            else:
                buf += inline(c)
            buf += c.tail or ""
        flush()


def render(blocks):
    out, prev = [], None
    for kind, text in blocks:
        if kind == "end":
            continue
        if kind == "code":
            fence = "````" if "```" in text else "```"
            text = f"{fence}\n{text}\n{fence}"
        out.append(("\n" if kind == prev and kind in ("li", "row") else "\n\n") + text)
        prev = kind
    return "".join(out).strip()


def read_epub(path):
    """Returns (title, author, description, [(chapter id, title, [section])])."""
    z = zipfile.ZipFile(path)
    opf = ET.fromstring(z.read("META-INF/container.xml")).find(".//{*}rootfile").get("full-path")
    root = ET.fromstring(z.read(opf))
    meta = lambda k: squash(" ".join((root.find(f".//{{*}}{k}").text or "").split())
                            if root.find(f".//{{*}}{k}") is not None else "")
    href = {i.get("id"): i.get("href") for i in root.iter() if tag(i) == "item"}
    chapters, extra = [], 0
    for ref in (i for i in root.iter() if tag(i) == "itemref"):
        name = posixpath.normpath(posixpath.join(posixpath.dirname(opf),
                                                 unquote(href[ref.get("idref")])))
        if SKIP_FILE.search(posixpath.basename(name)):
            continue
        text = z.read(name).decode("utf-8", "replace")
        text = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\w+);)(\w+);", " ", text)
        page = Page()
        page.walk(ET.fromstring(text).find(".//{*}body"))
        blocks = page.out
        heads = [i for i, b in enumerate(blocks) if b[0][0] == "h" and b[0][1:].isdigit()]
        if not heads or sum(len(b[1]) for b in blocks) < 1500:
            continue
        first = blocks[heads[0]][1]
        if re.fullmatch(r"(Chapter )?\d+", first) and len(heads) > 1:
            num, title, start = first.split()[-1], blocks[heads[1]][1], heads[1]
        else:
            m = re.match(r"Chapter (\d+)\s*[:.]?\s*(.*)", first)
            num, title, start = (m[1], m[2], heads[0]) if m else (None, first, heads[0])
        if num is None:
            if FRONT.match(title) or title == meta("title"):
                continue  # front matter, adverts and copyright pages
            extra += 1
            num = f"x{extra}"  # appendices and answer keys
        sections, cur = [], None
        for kind, t in blocks[start:]:
            if re.fullmatch("h[1-6]", kind):
                cur = {"level": int(kind[1]) if sections else 0, "head": t if sections else title,
                       "blocks": []}
                sections.append(cur)
            else:
                cur["blocks"].append((kind, t))
        chapters.append((num, title, sections))
    return meta("title"), meta("creator"), meta("description"), chapters


def slugify(s, words=None):
    parts = [w for w in re.findall(r"[a-z0-9]+", re.sub("['\u2019]", "", s.lower())) if w not in STOP]
    return "-".join(parts[:words])


# Starting points for browsing by task: each is a search over the finished library.
TOPICS = {
    "Host and service discovery": "nmap port scanning host discovery",
    "Passive recon and OSINT": "passive reconnaissance osint",
    "SMB, LDAP and SNMP enumeration": "smb enumeration ldap snmp",
    "Web content discovery and fuzzing": "directory brute force web fuzzing",
    "SQL injection": "sql injection", "Cross-site scripting": "cross-site scripting xss",
    "Command injection": "command injection", "File inclusion and upload": "file inclusion upload",
    "SSRF": "server-side request forgery", "API authentication and JWT": "api authentication jwt",
    "Broken access control and IDOR": "broken object level authorization",
    "Reverse and bind shells": "reverse shell", "Metasploit and payloads": "msfvenom payload",
    "Password attacks and hash cracking": "password cracking hashcat john",
    "Linux privilege escalation": "linux privilege escalation",
    "Windows privilege escalation": "windows privilege escalation",
    "Active Directory enumeration": "active directory enumeration bloodhound",
    "Kerberoasting and AS-REP roasting": "kerberoasting roasting",
    "Credential dumping": "dump credentials mimikatz lsass", "NTLM relay": "ntlm relay responder",
    "Lateral movement": "lateral movement pass the hash",
    "Pivoting and tunnelling": "pivoting tunneling port forwarding",
    "Persistence": "persistence techniques", "Antivirus and AMSI evasion": "amsi bypass evasion",
    "AWS": "aws s3 iam exploiting", "Azure and Entra ID": "azure ad enumeration",
    "Buffer overflows": "buffer overflow", "Wireless": "wpa2 wireless attack",
    "Forensics": "memory forensics volatility", "Report writing": "penetration test report writing",
}

GUIDE = """# Pentesting library

{n} books, split into chapters and numbered sections. Written for an LLM with a small
context: never load a whole book. Search, read one section, follow its links.

    books.py search "kerberoasting"        find sections (best first)
    books.py read BOOK:4.6                 read one section
    books.py toc BOOK [CHAPTER]            browse
    books.py list                          all books

Without the tool, open INDEX.md (books), TOPICS.md (sections by task), or
BOOK/INDEX.md (sections of a book). Section 4.6 is the heading "[4.6]" in BOOK/ch04-*.md.

Cite the section ID when you use something from it. Images are not included, only their
captions, so output shown as a screenshot in the book is missing. Books are from
{years}: check tool flags against `--help`.
"""


def build(src, out):
    epubs = sorted(pathlib.Path(src).rglob("*.epub"))
    if not epubs:
        sys.exit(f"no .epub files in {src}")
    out = pathlib.Path(out)
    new = out.with_name(out.name + ".new")
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    db_tmp = pathlib.Path("/tmp/library.db")  # SQLite writes are slow on a shared folder
    db_tmp.unlink(missing_ok=True)
    db = sqlite3.connect(db_tmp)
    db.executescript("""
        CREATE TABLE book(slug TEXT PRIMARY KEY, title, author, about, subject);
        CREATE TABLE section(n INTEGER PRIMARY KEY, id TEXT UNIQUE, slug, chapter, chapter_title,
                             level INT, head, body, aux INT);
        CREATE VIRTUAL TABLE fts USING fts5(head, chapter_title, book, body,
                                            tokenize='porter unicode61');""")
    index, years, slugs = {}, set(), set()
    for path in epubs:
        parts = path.relative_to(src).parts
        subject = parts[0] if len(parts) > 1 else "other"  # top-level folder
        title, author, about, chapters = read_epub(path)
        slug = slugify(title, 5)
        if slug in slugs or not chapters:
            sys.exit(f"{path.name}: " + ("duplicate name" if slug in slugs else "no chapters found"))
        slugs.add(slug)
        with zipfile.ZipFile(path) as z:
            opf = next(n for n in z.namelist() if n.endswith(".opf"))
            years.update(re.findall(r"<dc:date[^>]*>(\d{4})", z.read(opf).decode()))
        (new / slug).mkdir()
        db.execute("INSERT INTO book VALUES(?,?,?,?,?)", (slug, title, author, about, subject))
        toc = [f"# {title}\n\n{author}. {about}\n\nBook ID: `{slug}`\n"]
        count = 0
        for num, ctitle, sections in chapters:
            stem = f"ch{int(num):02d}" if num.isdigit() else num
            fname = f"{stem}-{slugify(ctitle, 7)}.md"
            toc.append(f"\n## {num}. {ctitle}\n\nFile: `{fname}`\n")
            md = [f"# {title}, chapter {num}: {ctitle}\n"]
            for i, s in enumerate(sections):
                sid, body = f"{num}.{i}", render(s["blocks"])
                aux = bool(AUX.match(s["head"]))
                md.append(f"\n{'#' * (max(s['level'], 1) + 1)} [{sid}] {s['head']}\n\n{body}\n")
                if i and not aux:
                    toc.append(f"{'  ' * (s['level'] - 1)}- {sid} {s['head']}")
                cur = db.execute("INSERT INTO section VALUES(NULL,?,?,?,?,?,?,?,?)",
                                 (f"{slug}:{sid}", slug, num, ctitle, s["level"], s["head"], body, aux))
                if not aux:
                    db.execute("INSERT INTO fts(rowid,head,chapter_title,book,body) VALUES(?,?,?,?,?)",
                               (cur.lastrowid, s["head"], ctitle, title, body))
                count += 1
            (new / slug / fname).write_text("\n".join(md), encoding="utf-8")
        (new / slug / "INDEX.md").write_text("\n".join(toc) + "\n", encoding="utf-8")
        index.setdefault(subject, []).append(f"\n### {title}\n\n`{slug}`: {about}\n\n" + "\n".join(
            f"- {n}. {t}" for n, t, _ in chapters))
        print(f"{slug}: {len(chapters)} chapters, {count} sections")
    db.commit()
    topics = ["# Sections by task\n\nRead one with `books.py read ID`. Picked by search ranking, "
              "so treat these as starting points."]
    for name, query in TOPICS.items():
        topics.append(f"\n## {name}\n")
        topics += [f"- `{r['id']}` {r['head']}" for r in find(db, query, None, 8)]
    db.execute("INSERT INTO fts(fts) VALUES('optimize')")
    db.commit()
    db.close()
    shutil.copy(db_tmp, new / "library.db")
    db_tmp.unlink()
    (new / "INDEX.md").write_text("# Books by subject\n" + "\n".join(
        f"\n## {s}\n" + "\n".join(b) for s, b in sorted(index.items())) + "\n", encoding="utf-8")
    (new / "TOPICS.md").write_text("\n".join(topics) + "\n", encoding="utf-8")
    (new / "README.md").write_text(GUIDE.format(n=len(epubs), years=f"{min(years)}-{max(years)}"),
                                   encoding="utf-8")
    shutil.copy(__file__, new / "books.py")
    if out.exists():
        if not (out / "library.db").exists():
            sys.exit(f"{out} exists and is not a library; not replacing it")
        shutil.rmtree(out)
    new.rename(out)

# ------------------------------------------------------------------- reading


def connect():
    path = HERE / "library.db"
    if not path.exists():
        sys.exit("no library.db next to this script; run build first")
    return sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)


def find(db, query, book, limit):
    """Sections matching all words first, then any of them."""
    db.row_factory = sqlite3.Row
    words = [w for w in re.findall(r"\w+", query.lower()) if w not in STOP]
    rows, seen = [], set()
    for joiner in (" ", " OR "):
        if not words or len(rows) >= limit:
            break
        for r in db.execute(
                "SELECT s.id, s.head, s.chapter_title, length(s.body) AS size, "
                "snippet(fts, 3, '', '', ' ... ', 28) AS snip "
                "FROM fts JOIN section s ON s.n = fts.rowid "
                "WHERE fts MATCH ? AND (? IS NULL OR s.slug = ?) AND length(s.body) > 200 "
                "ORDER BY bm25(fts, 8, 3, 1, 1) LIMIT ?",
                (joiner.join(f'"{w}"' for w in words), book, book, limit)):
            if r["id"] not in seen and len(rows) < limit:
                seen.add(r["id"])
                rows.append(r)
    return rows


def need_book(db, slug):
    if not db.execute("SELECT 1 FROM book WHERE slug=?", (slug,)).fetchone():
        sys.exit(f"no book '{slug}'; see: books.py list")


def cmd_list(db, a):
    last = None
    for subject, slug, title in db.execute("SELECT subject, slug, title FROM book ORDER BY subject, slug"):
        if subject != last:
            print(f"{subject}:")
            last = subject
        print(f"  {slug}  {title}")


def cmd_toc(db, a):
    need_book(db, a.book)
    if a.chapter:
        rows = db.execute("SELECT id, level, head FROM section WHERE slug=? AND chapter=? AND NOT aux "
                          "ORDER BY n", (a.book, a.chapter)).fetchall()
        if not rows:
            sys.exit(f"no chapter '{a.chapter}' in {a.book}")
        for sid, level, head in rows:
            print(f"{'  ' * level}{sid}  {head}")
    else:
        for num, title in db.execute("SELECT chapter, chapter_title FROM section WHERE slug=? "
                                     "GROUP BY chapter ORDER BY min(n)", (a.book,)):
            print(f"{num}  {title}")


def cmd_search(db, a):
    if a.book:
        need_book(db, a.book)
    rows = find(db, " ".join(a.words), a.book, a.n)
    if not rows:
        sys.exit("nothing found; try fewer or different words")
    for r in rows:
        print(f"{r['id']}  {r['head']}  (in: {r['chapter_title']}; {r['size']} chars)\n"
              f"    {squash(r['snip'])}")


def cmd_read(db, a):
    row = db.execute("SELECT n, slug, chapter, chapter_title, level, head, body FROM section "
                     "WHERE id=?", (a.id,)).fetchone()
    if not row:
        sys.exit(f"no section '{a.id}'; IDs look like pentesting-apis:4.6")
    n, slug, chapter, ctitle, level, head, body = row
    pages, cur = [], ""
    for line in body.splitlines(keepends=True):
        if cur and len(cur) + len(line) > PAGE:
            pages.append(cur)
            cur = ""
        cur += line
    pages.append(cur)
    if not 1 <= a.page <= len(pages):
        sys.exit(f"{a.id} has {len(pages)} page(s)")
    title = db.execute("SELECT title FROM book WHERE slug=?", (slug,)).fetchone()[0]
    print(f"[{a.id}] {head}\nFrom: {title}, chapter {chapter}: {ctitle}\n\n{pages[a.page - 1].strip()}")
    if a.page < len(pages):
        print(f"\nContinues: books.py read {a.id} {a.page + 1}  (page {a.page} of {len(pages)})")
        return
    rest = db.execute("SELECT id, level, head FROM section WHERE slug=? AND chapter=? AND n>? "
                      "AND NOT aux ORDER BY n", (slug, chapter, n)).fetchall()
    subs = []
    for sid, lvl, h in rest:
        if lvl <= level:
            break
        subs.append((sid, lvl, h))
    if subs:
        top = min(s[1] for s in subs)
        print("\nSubsections:" + "".join(f"\n  {s}  {h}" for s, lvl, h in subs if lvl == top))
    elif rest:
        print(f"\nNext: {rest[0][0]}  {rest[0][2]}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    s = sub.add_parser("toc"); s.add_argument("book"); s.add_argument("chapter", nargs="?")
    s = sub.add_parser("search"); s.add_argument("words", nargs="+")
    s.add_argument("-b", "--book"); s.add_argument("-n", type=int, default=8)
    s = sub.add_parser("read"); s.add_argument("id"); s.add_argument("page", nargs="?", type=int, default=1)
    s = sub.add_parser("build"); s.add_argument("src"); s.add_argument("out")
    a = p.parse_args()
    if a.cmd == "build":
        return build(a.src, a.out)
    {"list": cmd_list, "toc": cmd_toc, "search": cmd_search, "read": cmd_read}[a.cmd](connect(), a)


if __name__ == "__main__":
    main()
