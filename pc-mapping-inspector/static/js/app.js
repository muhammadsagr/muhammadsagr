// حالة التحميل: شريط أعلى الصفحة، ومنع الإرسال المكرر.
"use strict";

document.addEventListener("submit", (event) => {
  if (event.defaultPrevented) return;
  document.documentElement.classList.add("loading");
  // بعد بدء الإرسال، كي لا يسقط الزر من بيانات النموذج.
  setTimeout(() => {
    for (const button of event.target.querySelectorAll("button")) button.disabled = true;
  });
});

// عند الرجوع من ذاكرة المتصفح تعود الأزرار صالحة.
window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  document.documentElement.classList.remove("loading");
  for (const button of document.querySelectorAll("button")) button.disabled = false;
});

// التحديث الدوري: إذا انتهت الجلسة يعيد الخادم صفحة الدخول، فلا نضعها داخل الجدول.
document.addEventListener("htmx:beforeSwap", (event) => {
  const { xhr, requestConfig } = event.detail;
  const requested = new URL(requestConfig.path, location.href).pathname;
  if (xhr.responseURL && new URL(xhr.responseURL).pathname !== requested) {
    event.detail.shouldSwap = false;
    location.reload();
  }
});

// عند انتهاء التحليل تُحمّل الصفحة كاملة لعرض النتائج.
document.addEventListener("htmx:afterSwap", () => {
  if (document.querySelector("[data-reload]")) location.reload();
});

// شريط التحميل لطلبات المستخدم، دون التحديث الدوري.
const isPolling = (element) => element.getAttribute("hx-trigger")?.startsWith("every");
document.addEventListener("htmx:beforeRequest", (event) => {
  if (!isPolling(event.detail.elt)) document.documentElement.classList.add("loading");
});
document.addEventListener("htmx:afterRequest", (event) => {
  document.documentElement.classList.remove("loading");
  if (event.detail.successful || isPolling(event.detail.elt)) return;
  const notice = document.createElement("p");
  notice.className = "notice error";
  notice.setAttribute("role", "alert");
  notice.textContent = "تعذر تحميل البيانات. تأكد من الاتصال ثم حدّث الصفحة.";
  document.getElementById("main").prepend(notice);
});
