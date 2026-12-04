# MediaStudio — معالج صور وفيديو بثلاث لغات: C و C++ و C#

مشروع واحد يعمل فيه كل لغة في المكان الذي تتفوّق فيه:

| الطبقة | اللغة | ماذا تفعل | الملفات |
|---|---|---|---|
| النواة | **C** | نوع الصورة RGB24، و17 فلتراً على مستوى البكسل، وقراءة وكتابة BMP و PPM من الصفر | `native/c/` |
| المحرّك | **C++** | تحليل سلسلة الفلاتر، ومعالجة الفيديو بعدة خيوط (threads)، والتعامل مع ffmpeg، وواجهة C المُصدَّرة | `native/cpp/` |
| التطبيق | **C#** | واجهة سطر أوامر وقائمة تفاعلية، وشريط تقدّم، وإلغاء بـ Ctrl+C، ومعالجة مجلد كامل بالتوازي، وأنماط جاهزة (presets) | `dotnet/MediaStudio/` |

![معاينة: الأصل، @vintage، @sketch، فلاتر مخصّصة](docs/preview.jpg)

## كيف تترابط اللغات

```
 C#  (mediastudio)                    ← واجهة المستخدم
   │  P/Invoke  [DllImport("mediacore")]
   ▼
 C API  (native/include/mediacore.h)  ← دوال extern "C" بسيطة
   │
 C++  (libmediacore.so / mediacore.dll)
   │  Pipeline, processVideo, ffmpeg عبر pipes
   ▼
 C   (mpcore)                          ← الفلاتر وترميز BMP/PPM
```

- **C → C++**: تضمّن C++ ملف الترويسة `mpc.h` (المحاط بـ `extern "C"`)، وتغلّف `mp_image` في الكلاس `mp::Image` بنمط RAII حتى لا تتسرّب الذاكرة.
- **C++ → C**: يُصدِّر `api.cpp` ثماني دوال بصيغة C، ويحوّل الاستثناءات إلى أكواد خطأ مع رسالة.
- **C → C#**: يستدعي `Native.cs` تلك الدوال عبر P/Invoke. تُمرَّر النصوص بترميز UTF-8، ويُرسَل تقدّم الفيديو إلى C# عبر callback.

## المتطلبات

- CMake 3.16 أو أحدث، ومترجم C/C++ (GCC أو Clang أو MSVC)
- .NET 8 SDK
- ffmpeg و ffprobe في الـ PATH (لملفات PNG و JPG والفيديو. ملفات BMP و PPM لا تحتاجهما)

## البناء والتشغيل

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
```

```bash
cmake --build build -j
```

```bash
dotnet build dotnet/MediaStudio -c Release
```

يُنسخ `libmediacore` تلقائياً بجانب التطبيق. تشغيل كل شيء دفعة واحدة (بناء واختبارات وعرض توضيحي):

```bash
./scripts/demo.sh
```

## الاستخدام

```bash
dotnet/MediaStudio/bin/Release/net8.0/mediastudio filters
```

```bash
mediastudio image photo.jpg out.png "grayscale,contrast:1.4"
```

```bash
mediastudio video clip.mp4 noir.mp4 "@noir" --threads 8
```

```bash
mediastudio batch ./photos ./out "@vintage" --format jpg --parallel 4
```

```bash
mediastudio info clip.mp4
```

تشغيله بلا أوامر يفتح قائمة تفاعلية.

### صيغة سلسلة الفلاتر

فلاتر يفصل بينها `,` أو `|`، ولكل فلتر قيمة اختيارية بعد `:` أو `=`، مثل `blur:3,sharpen:1,vignette:0.5`.
`@اسم` يستبدل نمطاً جاهزاً: `@vintage` و `@noir` و `@comic` و `@sketch` و `@dream` و `@cinematic`.

الفلاتر: `grayscale` و `invert` و `sepia` و `brightness` و `contrast` و `saturation` و `gamma` و `threshold` و `posterize` و `blur` و `sharpen` و `edges` و `emboss` و `pixelate` و `vignette` و `flip_h` و `flip_v`.

## تفاصيل تقنية

- **الفيديو**: يفكّ ffmpeg ترميز الفيديو إلى إطارات RGB خام عبر pipe. يعالج C++ دفعة من الإطارات، كل إطار في خيط مستقل، ثم يكتبها بالترتيب إلى ffmpeg آخر يعيد الترميز (H.264). **الصوت الأصلي يُحفظ.**
- **الأمان**: تُشغَّل العمليات الفرعية بـ `posix_spawnp` ومعاملات منفصلة بلا shell، فلا خطر من أسماء ملفات فيها مسافات أو رموز. تُفتح الأنابيب بـ `O_CLOEXEC` حتى لا تتسرّب بين عمليات تعمل بالتوازي.
- **الإلغاء**: يعيد الـ callback قيمة غير صفرية، فيتوقف المحرّك ويُغلق ffmpeg بنظافة، ويبقى ما عولج من الفيديو حتى لحظة الإلغاء.
- **التصدير**: تُصدِّر المكتبة المشتركة دوال `mp_*` فقط، أما الباقي فمخفي (`-fvisibility=hidden`).

## الاختبارات

```bash
cd build && ctest --output-on-failure
```

- `test_filters` (بلغة C): كل فلتر على أحجام غريبة (1×1 والأحجام الفردية)، وخصائص رياضية للفلاتر، وحفظ وقراءة BMP و PPM، ورفض الملفات التالفة.
- `test_engine` (بلغة C++): تحليل سلسلة الفلاتر وأخطائها، وتحويل صورة عبر ffmpeg بلا فقدان، وفيديو بصوت عبر عدة خيوط، والإلغاء.

جُرِّبت الاختبارات على Linux، ومرّت أيضاً تحت AddressSanitizer و UBSan. شيفرة Windows (`_popen`) موجودة لكنها لم تُختبر بعد.

## أفكار للتطوير

- واجهة رسومية بـ Avalonia (تعمل على Windows و Linux و macOS) فيها معاينة حيّة
- تسريع الفلاتر في C بتعليمات SIMD (SSE/AVX/NEON)
- فلاتر تغيّر الحجم: تدوير وقصّ وتكبير
