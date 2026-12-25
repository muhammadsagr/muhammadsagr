// سحب وإفلات مع شريط تقدم. دون هذا الملف يبقى النموذج العادي صالحاً.
"use strict";

const form = document.getElementById("upload-form");
const input = form.elements.file;
const zone = form.querySelector(".dropzone");
const errors = document.getElementById("upload-errors");
const progress = document.getElementById("upload-progress");
const bar = document.getElementById("upload-bar");
const button = form.querySelector("button");
const maxBytes = Number(form.dataset.maxBytes);

form.querySelector(".drop-hint").hidden = false;

function showErrors(messages) {
  errors.replaceChildren(
    ...messages.map((message) => {
      const item = document.createElement("li");
      item.textContent = message;
      return item;
    }),
  );
}

function checkFile() {
  const [file] = input.files;
  const tooLarge = Boolean(file) && file.size > maxBytes;
  showErrors(tooLarge ? [`الملف أكبر من الحد ${Math.floor(maxBytes / 1048576)} MB.`] : []);
  return !tooLarge;
}

input.addEventListener("change", checkFile);

for (const name of ["dragenter", "dragover"]) {
  zone.addEventListener(name, (event) => {
    event.preventDefault();
    zone.classList.add("over");
  });
}
for (const name of ["dragleave", "drop"]) {
  zone.addEventListener(name, () => zone.classList.remove("over"));
}
zone.addEventListener("drop", (event) => {
  event.preventDefault();
  if (event.dataTransfer.files.length > 1) {
    showErrors(["أفلت ملفاً واحداً في كل مرة."]);
  } else if (event.dataTransfer.files.length === 1) {
    input.files = event.dataTransfer.files;
    checkFile();
  }
});

function finish(messages) {
  progress.hidden = true;
  button.disabled = false;
  showErrors(messages);
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!checkFile()) return;
  const request = new XMLHttpRequest();
  request.open("POST", form.action);
  request.setRequestHeader("Accept", "application/json");
  request.upload.addEventListener("progress", (e) => {
    if (e.lengthComputable) bar.value = (e.loaded / e.total) * 100;
  });
  request.addEventListener("error", () => finish(["انقطع الاتصال. لم يُرفع الملف، حاول مرة أخرى."]));
  request.addEventListener("load", () => {
    let answer = {};
    try {
      answer = JSON.parse(request.responseText);
    } catch {
      // صفحة خطأ أو دخول بدل JSON
    }
    if (answer.url) {
      location.assign(answer.url);
    } else if (request.status === 413) {
      finish(["الملف أكبر من الحد المسموح في الخادم."]);
    } else {
      finish(answer.errors ?? ["لم يُقبل الرفع. حدّث الصفحة، وتأكد من أنك ما زلت مسجلاً، ثم حاول."]);
    }
  });
  const data = new FormData(form);
  bar.value = 0;
  progress.hidden = false;
  button.disabled = true;
  showErrors([]);
  request.send(data);
});
