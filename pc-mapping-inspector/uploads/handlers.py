from django.conf import settings
from django.core.files.uploadhandler import FileUploadHandler, SkipFile


class SizeLimitHandler(FileUploadHandler):
    """يوقف الكتابة على القرص عند تجاوز الحد، ويترك للنموذج عرض رسالة واضحة.

    يعمل قبل فحص الصلاحية لأن CSRF يقرأ الطلب أولاً، لذلك يحد أيضاً ما يستطيع
    غير المسجل كتابته. حد Content-Length يُضبط في nginx.
    """

    def new_file(self, *args, **kwargs):
        super().new_file(*args, **kwargs)
        self.received = getattr(self, "received", 0)  # مجموع كل ملفات الطلب

    def receive_data_chunk(self, raw_data, start):
        self.received += len(raw_data)
        if self.received > settings.UPLOAD_MAX_BYTES:
            self.request.upload_too_large = True
            raise SkipFile
        return raw_data

    def file_complete(self, file_size):
        return None
