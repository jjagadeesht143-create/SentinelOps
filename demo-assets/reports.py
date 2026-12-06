"""Daily sales report builder."""


def load_rows():
    return [{"sku": "A-100", "count": "12"}, {"sku": "B-200", "count": "N/A"}]


def build_report():
    rows = load_rows()
    total = 0
    for row in rows:
        count = int(row["count"])
        total += count
    return {"total_items": total}
