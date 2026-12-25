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
