"""رحلة المستخدم في متصفح فعلي: دخول، ثم رفع، ثم عرض النسب، ثم تصدير Excel."""

import os
from pathlib import Path

import pytest
from django_q.models import OrmQ
from openpyxl import load_workbook
from playwright.sync_api import expect

from accounts.models import User
from comparisons.models import Comparison
from comparisons.tasks import run_comparison
from projects.models import Membership, Project, Role
from rules.checks import check_upload
from uploads import tasks
from uploads.models import Upload

os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")  # Playwright يشغّل حلقة أحداث
FIXTURE = Path(__file__).parents[1] / "fixtures" / "customers.xml"
PASSWORD = "correct-horse-battery"


@pytest.fixture(autouse=True)
def private_storage(settings, tmp_path):
    settings.UPLOAD_ROOT = tmp_path / "uploads"


@pytest.fixture
def problems(page, live_server):
    """أخطاء المتصفح، ومنها مخالفات CSP، وأي طلب إلى خارج الخادم."""
    found = []
    page.on("pageerror", lambda e: found.append(f"pageerror: {e}"))
    page.on("console", lambda m: m.type == "error" and found.append(f"console: {m.text}"))
    page.on(
        "request",
        lambda r: (
            r.url.startswith((live_server.url, "data:", "blob:"))
            or found.append(f"external: {r.url}")
        ),
    )
    return found


def test_upload_to_export(page, live_server, problems, tmp_path):
    editor = User.objects.create_user("editor", password=PASSWORD)
    project = Project.objects.create(name="DWH")
    Membership.objects.create(project=project, user=editor, role=Role.EDITOR)

    page.goto(live_server.url)
    page.fill("[name=username]", "editor")
    page.fill("[name=password]", PASSWORD)
    page.click("button.primary")
    page.click("text=DWH")

    page.click("nav >> text=الملفات")
    page.click("text=رفع ملف")
    page.set_input_files("[name=file]", FIXTURE)
    page.select_option("[name=environment]", "dev")
    page.click("text=رفع وتحليل")
    expect(page.locator("#status")).to_contain_text("في الانتظار")
    assert OrmQ.objects.count() == 1
    tasks.process_upload(Upload.objects.get().pk)  # ما ينفذه العامل

    page.click("text=عرض الـ Mappings")
    page.fill("[name=q]", "dim_cust")
    page.wait_for_url("**q=dim_cust**")
    page.click("text=m_DIM_CUSTOMER")
    row = page.locator("tr", has_text="DIM_CUSTOMER.FULL_NAME")
    expect(row).to_contain_text("CUSTOMERS.FIRST_NAME")
    expect(row).to_contain_text("CUSTOMERS.LAST_NAME")

    page.click("text=DIM_CUSTOMER.FULL_NAME")
    expect(page.locator("#graph[data-nodes]")).to_be_visible()
    expect(page.locator("#graph-state")).to_be_hidden()
    expect(page.locator("table")).to_contain_text("v_FIRST || ' ' || LAST_NAME")

    page.click("nav >> text=الرسم")
    expect(page.locator("#graph")).to_have_attribute("data-nodes", "8")
    page.evaluate("lineageGraph.getElementById('FIL_AMOUNT').select()")
    expect(page.locator("#graph-detail h2")).to_have_text("FIL_AMOUNT")

    page.click("text=التحويلات والتعبيرات")
    page.click("summary:has-text('EXP_CUSTOMER')")
    expect(page.locator("details[open]")).to_contain_text(":LKP.LKP_COUNTRY(UPPER(COUNTRY_CODE))")

    with page.expect_download() as download:
        page.click("text=تصدير Excel")
    target = tmp_path / "out.xlsx"
    download.value.save_as(target)
    rows = load_workbook(target)["نسب الحقول"].iter_rows(min_row=2, values_only=True)
    assert {r[1]: r[2] for r in rows}["NOTES"] == "غير موصول"

    page.click("nav >> text=البحث")
    page.fill("[name=q]", "first_name")
    page.press("[name=q]", "Enter")
    page.click("text=حقول الجداول")
    page.click("td >> text=FIRST_NAME")
    expect(page.locator("h2").first).to_contain_text("CUSTOMERS.FIRST_NAME")
    expect(page.locator("#graph")).to_have_attribute("data-nodes", "2")
    expect(page.locator("table")).to_contain_text("DIM_CUSTOMER.FULL_NAME")

    page.click("nav >> text=المخالفات")
    row = page.locator("tr", has_text="حقول هدف بلا مصدر")
    expect(row).to_contain_text("NOTES")
    row.locator("[name=finding]").check()
    page.click("button:has-text('تطبيق')")
    expect(page.locator("#decision_reason:invalid")).to_have_count(1)  # القبول دون سبب لا يُرسل
    page.fill("#decision_reason", "حقل محجوز")
    page.click("button:has-text('تطبيق')")
    expect(page.locator(".notice")).to_contain_text("تغيرت حالة 1")
    page.select_option("[name=status] >> nth=0", "accepted")
    expect(page.locator("#results tbody tr")).to_have_count(1)
    expect(page.locator("#results")).to_contain_text("حقل محجوز")

    page.click("nav >> text=القواعد")
    page.click("text=وصف غائب")
    page.uncheck("[name=enabled]")
    page.click("button.primary")
    page.click("nav >> text=المخالفات")
    expect(page.locator("#check-state")).to_contain_text("ينتظر هذا الملف الفحص")
    check_upload(Upload.objects.get().pk)
    expect(page.locator("#check-state .notice")).to_have_count(0, timeout=10_000)
    expect(page.locator("#results")).to_contain_text("لا توجد مخالفات مطابقة")

    page.click("nav >> text=الملفات")
    page.click("text=رفع ملف")
    changed = FIXTURE.read_text(encoding="utf-8").replace("AMOUNT &gt; 0", "AMOUNT &gt; 100")
    page.set_input_files(
        "[name=file]", {"name": "v2.xml", "mimeType": "text/xml", "buffer": changed.encode()}
    )
    page.select_option("[name=environment]", "test")
    page.click("text=رفع وتحليل")
    expect(page.locator("#status")).to_contain_text("في الانتظار")
    tasks.process_upload(Upload.objects.first().pk)
    page.click("nav >> text=المقارنة")
    page.click("button:has-text('مقارنة')")
    expect(page.locator("#comparison-state")).to_contain_text("قيد المقارنة")
    run_comparison(Comparison.objects.get().pk)
    page.click("#results >> text=m_DIM_CUSTOMER", timeout=10_000)
    expect(page.locator("mark")).to_have_text(["0", "100"])

    page.click("nav >> text=تقييم الترحيل")
    expect(page.locator("#results tbody tr")).to_have_count(1)
    expect(page.locator("#results")).to_contain_text("Lookup يُستدعى من تعبير: 1")
    assert problems == []
