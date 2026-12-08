"""Generate the document fixtures used by the tests.

Run from backend/:  uv run python -m tests.fixtures.documents.generate

The people, companies and schools are fictional. Files are committed so tests
do not depend on this script, but regenerating them must keep the tests green.
"""

from __future__ import annotations

import io
from pathlib import Path

import docx
import pymupdf
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Pt

OUT = Path(__file__).parent

CSS = """
* { font-family: sans-serif; }
body { font-size: 10pt; line-height: 1.25; }
h1 { font-size: 16pt; margin: 0 0 2pt 0; }
h2 { font-size: 11pt; margin: 8pt 0 2pt 0; text-transform: uppercase; }
p { margin: 0 0 2pt 0; }
ul { margin: 0 0 2pt 14pt; padding: 0; }
li { margin: 0; }
"""

RESUME_HEADER = """
<h1>Priya Raman</h1>
<p>priya.raman@example.com | +91 98765 43210 | Bengaluru, India</p>
<p>linkedin.com/in/priya-raman-dev | github.com/priyaraman</p>
"""

RESUME_BODY = """
<h2>Summary</h2>
<p>Final-year computer science student focused on backend systems and data pipelines.</p>
<h2>Education</h2>
<p>B.Tech in Computer Science, Northfield Institute of Technology, 2021 - 2025, CGPA: 8.7/10</p>
<p>Senior Secondary (Class XII), Lakeview Public School, 2021, Percentage: 92%</p>
<h2>Experience</h2>
<p>Backend Engineering Intern | Brightpath Analytics | May 2024 - Jul 2024</p>
<ul>
<li>Built a FastAPI service that cut report generation time by 40%</li>
<li>Wrote PostgreSQL migrations and integration tests with pytest</li>
<li>Containerised two services with Docker and set up GitHub Actions CI</li>
</ul>
<p>Teaching Assistant | Northfield Institute of Technology | Aug 2023 - Dec 2023</p>
<ul>
<li>Led weekly lab sessions on data structures for 60 students</li>
</ul>
<h2>Projects</h2>
<p>Campus Event Finder | React, Node.js, MongoDB</p>
<ul><li>Search and RSVP app used by 1,200 students; added caching with Redis</li></ul>
<p>Log Anomaly Detector | Python, scikit-learn</p>
<ul><li>Flagged unusual server log patterns with an isolation forest model</li></ul>
<h2>Technical Skills</h2>
<p>Languages: Python, Java, SQL, JavaScript</p>
<p>Frameworks: FastAPI, Django, React</p>
<p>Tools: Docker, Git, PostgreSQL, Redis, Linux</p>
<h2>Certifications</h2>
<p>AWS Certified Cloud Practitioner (2024)</p>
<h2>Achievements</h2>
<p>Winner, Smart Campus Hackathon 2023 (out of 85 teams)</p>
"""


def _html_pdf(pages: list[str], *, two_columns: list[tuple[str, str]] | None = None) -> bytes:
    document = pymupdf.open()
    for html in pages:
        page = document.new_page(width=595, height=842)
        page.insert_htmlbox(pymupdf.Rect(48, 40, 547, 800), html, css=CSS)
    if two_columns:
        for left, right in two_columns:
            page = document.new_page(width=595, height=842)
            page.insert_htmlbox(pymupdf.Rect(48, 40, 547, 110), RESUME_HEADER, css=CSS)
            page.insert_htmlbox(pymupdf.Rect(48, 120, 285, 800), left, css=CSS)
            page.insert_htmlbox(pymupdf.Rect(310, 120, 547, 800), right, css=CSS)
    document.set_metadata({"creator": "fixture-generator", "producer": "PyMuPDF"})
    return document.tobytes(garbage=3, deflate=True)


def resume_standard_pdf() -> bytes:
    return _html_pdf([RESUME_HEADER + RESUME_BODY])


def resume_two_column_pdf() -> bytes:
    left = """
<h2>Skills</h2>
<p>Python, Go, SQL</p><p>Kubernetes, Terraform, AWS</p>
<h2>Certifications</h2><p>Certified Kubernetes Administrator (2023)</p>
<h2>Education</h2>
<p>M.Tech in Software Systems, Riverbend University, 2018 - 2020</p>
"""
    right = """
<h2>Work Experience</h2>
<p>Site Reliability Engineer | Northwind Cloud | Jan 2021 - Present</p>
<ul><li>Reduced on-call pages by 35% by automating runbooks in Go</li>
<li>Migrated 40 services to Kubernetes with zero downtime</li></ul>
<p>Software Engineer | Contoso Labs | Jul 2020 - Dec 2020</p>
<ul><li>Built internal deployment tooling in Python</li></ul>
<h2>Projects</h2>
<p>Chaos Toolkit Plugins | Go</p>
<ul><li>Open-source fault injection plugins with 300 GitHub stars</li></ul>
"""
    return _html_pdf([], two_columns=[(left, right)])


def resume_multipage_pdf() -> bytes:
    """Two content pages with a blank page in between."""
    document = pymupdf.open()
    first = document.new_page(width=595, height=842)
    first.insert_htmlbox(
        pymupdf.Rect(48, 40, 547, 800),
        RESUME_HEADER + RESUME_BODY.split("<h2>Projects</h2>")[0],
        css=CSS,
    )
    document.new_page(width=595, height=842)  # intentionally blank
    third = document.new_page(width=595, height=842)
    third.insert_htmlbox(
        pymupdf.Rect(48, 40, 547, 800),
        "<h2>Projects</h2>" + RESUME_BODY.split("<h2>Projects</h2>")[1],
        css=CSS,
    )
    return document.tobytes(garbage=3, deflate=True)


def resume_scanned_pdf() -> bytes:
    """Image-only pages: what a phone scan or 'print to image' produces."""
    source = pymupdf.open(stream=resume_standard_pdf(), filetype="pdf")
    pixmap = source[0].get_pixmap(dpi=110)
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_image(page.rect, pixmap=pixmap)
    return document.tobytes(garbage=3, deflate=True)


def resume_encrypted_pdf() -> bytes:
    document = pymupdf.open(stream=resume_standard_pdf(), filetype="pdf")
    return document.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="open-sesame", owner_pw="owner-pw"
    )


def resume_corrupted_pdf() -> bytes:
    data = resume_standard_pdf()
    return data[: len(data) // 3]  # truncated mid-stream


def blank_pdf() -> bytes:
    document = pymupdf.open()
    document.new_page(width=595, height=842)
    document.new_page(width=595, height=842)
    return document.tobytes()


def long_pdf(pages: int = 45) -> bytes:
    document = pymupdf.open()
    for number in range(pages):
        page = document.new_page(width=595, height=842)
        page.insert_htmlbox(
            pymupdf.Rect(48, 40, 547, 800),
            f"<h2>Appendix page {number + 1}</h2><p>"
            + "Lorem ipsum dolor sit amet. " * 40
            + "</p>",
            css=CSS,
        )
    return document.tobytes(garbage=3, deflate=True)


def job_pdf() -> bytes:
    return _html_pdf([JOB_HTML])


JOB_TEXT = """Senior Backend Engineer
Company: Brightpath Analytics
Location: Pune, India (hybrid)

About the role
We are hiring a Senior Backend Engineer to scale our analytics platform.

Responsibilities
- Design and build REST APIs in Python
- Own PostgreSQL schema design and query performance
- Mentor junior engineers and review code

Requirements
- 5+ years of backend development experience
- Strong Python and FastAPI or Django
- Solid SQL and PostgreSQL
- Experience with Docker and CI/CD pipelines
- Bachelor's degree in Computer Science or a related field

Nice to have
- Kubernetes in production
- Experience with Kafka or other event streaming
- Familiarity with AWS

We value clear communication and ownership.
"""

JOB_HTML = "".join(
    f"<h2>{line}</h2>"
    if line in {"Responsibilities", "Requirements", "Nice to have", "About the role"}
    else (f"<ul><li>{line[2:]}</li></ul>" if line.startswith("- ") else f"<p>{line}</p>")
    for line in JOB_TEXT.splitlines()
    if line.strip()
)


# --------------------------------------------------------------------------- DOCX


_EXTRA_NS = (
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:v="urn:schemas-microsoft-com:vml"'
)


def _textbox_paragraph_xml(text: str) -> str:
    """A run containing a DrawingML text box plus Word's VML fallback copy."""
    return f"""
<w:p {nsdecls("w", "wp", "a")} {_EXTRA_NS}>
 <w:r>
  <mc:AlternateContent>
   <mc:Choice Requires="wps">
    <w:drawing><wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0"
        relativeHeight="1" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">
     <wp:simplePos x="0" y="0"/>
     <wp:positionH relativeFrom="column"><wp:posOffset>0</wp:posOffset></wp:positionH>
     <wp:positionV relativeFrom="paragraph"><wp:posOffset>0</wp:posOffset></wp:positionV>
     <wp:extent cx="2000000" cy="400000"/><wp:wrapNone/><wp:docPr id="99" name="Box"/>
     <a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">
      <wps:wsp><wps:cNvSpPr txBox="1"/><wps:spPr/>
       <wps:txbx><w:txbxContent><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:txbxContent></wps:txbx>
       <wps:bodyPr/></wps:wsp>
     </a:graphicData></a:graphic></wp:anchor></w:drawing>
   </mc:Choice>
   <mc:Fallback><w:pict><v:shape><v:textbox><w:txbxContent><w:p><w:r><w:t>{text}</w:t></w:r></w:p>
   </w:txbxContent></v:textbox></v:shape></w:pict></mc:Fallback>
  </mc:AlternateContent>
 </w:r>
</w:p>"""


def _sdt_xml(text: str) -> str:
    return f"""
<w:sdt {nsdecls("w")}><w:sdtPr><w:alias w:val="Objective"/></w:sdtPr>
 <w:sdtContent><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:sdtContent></w:sdt>"""


def resume_docx() -> bytes:
    """Template-style resume: contact in the page header, headings, a skills
    table with a merged cell, bullet lists, a content control and a text box."""
    document = docx.Document()
    document.styles["Normal"].font.size = Pt(10)
    header = document.sections[0].header
    header.paragraphs[0].text = "Arjun Mehta | arjun.mehta@example.com | +1 415 555 0142"
    body = document.element.body

    document.add_heading("Arjun Mehta", level=0)
    document.add_heading("Objective", level=1)
    # Insert before the trailing section properties, as Word itself does.
    body.insert(
        len(body) - 1,
        parse_xml(_sdt_xml("Aspiring data engineer who enjoys building reliable pipelines.")),
    )
    body.insert(len(body) - 1, parse_xml(_textbox_paragraph_xml("Open to relocation")))
    document.add_heading("Education", level=1)
    document.add_paragraph("B.S. in Statistics, Westbrook University, 2020 - 2024, GPA: 3.8/4.0")
    document.add_heading("Professional Experience", level=1)
    document.add_paragraph("Data Engineering Intern | Lumen Retail | Jun 2023 - Aug 2023")
    for item in (
        "Built Airflow DAGs loading 2M rows per day into Snowflake",
        "Wrote dbt models and data quality tests",
    ):
        document.add_paragraph(item, style="List Bullet")
    document.add_heading("Technical Skills", level=1)
    table = document.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "Languages"
    table.cell(0, 1).text = "Python, SQL, R"
    table.cell(1, 0).text = "Data"
    table.cell(1, 1).text = "Airflow, dbt, Snowflake, Pandas"
    merged = table.cell(2, 0).merge(table.cell(2, 1))
    merged.text = "Tools: Git, Docker, Tableau"
    document.add_heading("Leadership", level=1)
    document.add_paragraph("President, Data Science Club (2022 - 2023)", style="List Bullet")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def resume_unusual_docx() -> bytes:
    """No heading styles, letter-spaced headings, no education section."""
    document = docx.Document()
    for line in (
        "SAM ORTIZ",
        "sam.ortiz@example.org",
        "",
        "W O R K   H I S T O R Y",
        "Freelance Web Developer, 2019 - Present",
        "• Delivered 25 client websites using WordPress and Next.js",
        "",
        "S K I L L S",
        "HTML, CSS, JavaScript, Next.js, WordPress, Figma",
    ):
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def job_docx() -> bytes:
    document = docx.Document()
    for line in JOB_TEXT.splitlines():
        if not line.strip():
            continue
        if line in {"Responsibilities", "Requirements", "Nice to have", "About the role"}:
            document.add_heading(line, level=2)
        elif line.startswith("- "):
            document.add_paragraph(line[2:], style="List Bullet")
        else:
            document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def empty_docx() -> bytes:
    buffer = io.BytesIO()
    docx.Document().save(buffer)
    return buffer.getvalue()


FIXTURES = {
    "resume_standard.pdf": resume_standard_pdf,
    "resume_two_column.pdf": resume_two_column_pdf,
    "resume_multipage.pdf": resume_multipage_pdf,
    "resume_scanned.pdf": resume_scanned_pdf,
    "resume_encrypted.pdf": resume_encrypted_pdf,
    "resume_corrupted.pdf": resume_corrupted_pdf,
    "blank.pdf": blank_pdf,
    "resume_template.docx": resume_docx,
    "resume_unusual.docx": resume_unusual_docx,
    "job_backend.pdf": job_pdf,
    "job_backend.docx": job_docx,
    "empty.docx": empty_docx,
}


def main() -> None:
    for name, build in FIXTURES.items():
        (OUT / name).write_bytes(build())
        print(f"wrote {name}")
    (OUT / "job_backend.txt").write_text(JOB_TEXT, encoding="utf-8")


if __name__ == "__main__":
    main()
