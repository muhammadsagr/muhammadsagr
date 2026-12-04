# دردشة لحظية: Java + JavaScript

تطبيق دردشة جماعية لحظية. الخادم مكتوب بـ **Java (Spring Boot)** ويتواصل مع واجهة **JavaScript** في المتصفح عبر **WebSocket** باستخدام بروتوكول **STOMP**.

![لقطة شاشة](docs/screenshot.png)

## المميزات

- رسائل تصل لكل المتصلين لحظياً، بدون تحديث الصفحة
- قائمة المتصلين الآن تتحدث عند الدخول والخروج
- مؤشر "فلان يكتب الآن…"
- عند الدخول ترى آخر 50 رسالة
- لا يمكن أن يتكرر الاسم بين شخصين متصلين (ولا فرق بين الأحرف الكبيرة والصغيرة)
- إعادة اتصال تلقائية إذا انقطع الاتصال أو أُعيد تشغيل الخادم
- تنبيه بعدد الرسائل الجديدة في عنوان التبويب عندما تكون في تبويب آخر
- واجهة عربية من اليمين لليسار، وتعمل على الجوال

## التشغيل على جهازك

> **مهم:** الخادم يجب أن يعمل على **نفس الجهاز** الذي تفتح منه المتصفح، لأن `localhost` يعني "هذا الجهاز".
> إذا ظهرت رسالة "لا يمكن الوصول إلى هذا الموقع" فالخادم غير مشغّل.

تحتاج **Java 17** أو أحدث فقط. لا داعي لتثبيت Maven، فالمشروع يحمّله تلقائياً عبر `mvnw`.

1. نزّل المشروع وانتقل إلى الفرع:

```bash
git clone https://github.com/muhammadsagr/muhammadsagr.git
cd muhammadsagr
git checkout claude/affectionate-ptolemy-o78mqm
cd realtime-chat
```

2. شغّل الخادم:

- **Windows:** `mvnw.cmd spring-boot:run`
- **Mac / Linux:** `./mvnw spring-boot:run`

3. انتظر حتى يظهر في الطرفية سطر فيه `Started ChatApplication`، **واترك النافذة مفتوحة**، فإغلاقها يوقف الخادم.

4. افتح <http://localhost:8080> في نافذتين أو متصفحين، وادخل باسمين مختلفين.

**للتجربة من الجوال** على نفس شبكة الـ Wi-Fi: افتح `http://<عنوان-IP-لجهازك>:8080`. تجد العنوان بالأمر `ipconfig` على Windows أو `ifconfig` على Mac.

لتشغيل الاختبارات: `./mvnw test`

## كيف تعمل؟

```
 المتصفح (JavaScript)                         الخادم (Java / Spring Boot)
 ────────────────────                         ───────────────────────────
  StompJs.Client  ── WebSocket  /ws ──────▶   WebSocketConfig
                                                 │
  publish  /app/chat.join    ──────────────▶   ChatController.join()
  publish  /app/chat.send    ──────────────▶   ChatController.send()
  publish  /app/chat.typing  ──────────────▶   ChatController.typing()
                                                 │
  subscribe /topic/public    ◀── للجميع ────   ChatService.broadcast()
  subscribe /topic/users     ◀── للجميع ────   قائمة المتصلين
  subscribe /topic/typing    ◀── للجميع ────   من يكتب الآن
  subscribe /user/queue/...  ◀── لك وحدك ───   تأكيد الدخول والأخطاء
```

- **`/app/...`**: رسائل من المتصفح إلى دوال `@MessageMapping` في Java.
- **`/topic/...`**: بث جماعي، أي رسالة تُنشر هنا تصل لكل مشترك.
- **`/user/queue/...`**: رد خاص لشخص واحد، مثل "هذا الاسم مستخدم".

## هيكل المشروع

```
realtime-chat/
├── pom.xml
└── src/
    ├── main/java/com/example/chat/
    │   ├── ChatApplication.java          نقطة البداية
    │   ├── config/WebSocketConfig.java   إعداد WebSocket و STOMP
    │   ├── controller/
    │   │   ├── ChatController.java       استقبال الرسائل والتحقق منها
    │   │   ├── PresenceListener.java     اكتشاف خروج المستخدم
    │   │   └── ChatRestController.java   /api/users و /api/messages
    │   ├── model/                        شكل البيانات (records)
    │   └── service/
    │       ├── ChatService.java          البث للجميع
    │       ├── OnlineUserRegistry.java   من المتصل الآن (آمن مع تعدد الخيوط)
    │       └── MessageHistory.java       آخر 50 رسالة في الذاكرة
    ├── main/resources/static/
    │   ├── index.html
    │   ├── style.css
    │   └── app.js                        كل منطق الواجهة
    └── test/java/.../ChatIntegrationTest.java
```

## الأمان

- **اسم المرسل يحدده الخادم** من جلسة الاتصال، ولا يُقرأ من الرسالة نفسها، فلا يستطيع أحد أن يرسل باسم شخص آخر.
- **وقت الرسالة ومعرّفها** يضعهما الخادم كذلك.
- **التحقق من المدخلات في Java:** الاسم من 2 إلى 20 حرفاً (حروف وأرقام)، والرسالة غير فارغة ولا تتجاوز 1000 حرف.
- **الحماية من XSS:** الواجهة تعرض كل نص المستخدمين عبر `textContent` وليس `innerHTML`، فرسالة مثل `<script>` تظهر نصاً عادياً ولا تُنفَّذ.

## الاختبارات

يشغّل `ChatIntegrationTest` الخادم الحقيقي على منفذ عشوائي، ثم يتصل به عدة عملاء STOMP كما يفعل المتصفح، ويتحقق من:

1. وصول الرسالة من شخص إلى الجميع، ووصول السجل للقادم الجديد
2. تحديث قائمة المتصلين عند الدخول والخروج
3. رفض الاسم المكرر، ووصول رسالة الخطأ لصاحبها فقط
4. رفض الاسم غير الصالح، والرسالة الفارغة أو الطويلة، والإرسال قبل الدخول
5. أن مؤشر الكتابة يستخدم الاسم الحقيقي ولا يمكن تزويره

## أفكار للتطوير

- **غرف متعددة:** استبدل `/topic/public` بـ `/topic/room.{id}`
- **رسائل خاصة:** باستخدام `convertAndSendToUser`
- **حفظ دائم للرسائل:** بقاعدة بيانات عبر Spring Data JPA بدلاً من الذاكرة
- **تسجيل دخول حقيقي:** Spring Security مع JWT
- **تحديد معدل الإرسال:** لمنع الإغراق بالرسائل (Rate limiting)
- **عدة خوادم معاً:** استبدال الوسيط البسيط بـ RabbitMQ أو Redis
