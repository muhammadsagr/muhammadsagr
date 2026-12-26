import os

bind = "0.0.0.0:8000"
worker_class = "gthread"
workers = int(os.environ.get("WEB_WORKERS", "3"))
threads = 4
timeout = 120  # التصدير الكبير ثوانٍ، والتحليل نفسه في worker
worker_tmp_dir = "/dev/shm"  # noqa: S108
max_requests = 1000  # يعيد تشغيل العملية دورياً لتحرير الذاكرة
max_requests_jitter = 100
control_socket_disable = True
