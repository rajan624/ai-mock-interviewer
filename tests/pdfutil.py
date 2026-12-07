def make_pdf(lines: list[str]) -> bytes:
    """Tiny valid one-page PDF with text (no external libs)."""
    esc = lambda s: s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    body = "BT /F1 11 Tf 50 780 Td 14 TL " + " ".join(f"({esc(l)}) Tj T*" for l in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(body)} >>\nstream\n{body}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF"
    return out.encode()


RESUME_LINES = [
    "Rajan Kumar - Backend Developer - rajan.test@example.com - +91 98765 43210",
    "Experience: 4 years Python, Django, FastAPI, Celery, Redis, PostgreSQL",
    "Built a multi-tenant order sync service handling vendor webhooks with Celery retries",
    "Designed REST APIs for the mobile app and reduced p95 latency using Redis caching",
    "Migrated cron jobs to Celery beat and implemented idempotent task processing",
]
