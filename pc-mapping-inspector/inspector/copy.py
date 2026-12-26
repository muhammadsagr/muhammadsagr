"""كتابة سريعة بأمر COPY لجداول النتائج، ولكل صف فيها مالك مثل ``upload``."""

from collections.abc import Iterator

from django.db import connection

_BATCH = 20_000


class CopyWriter:
    """يجمع صفوف جدول واحد ويرسلها على دفعات."""

    def __init__(
        self, model, owner_id: int, *, owner: str = "upload_id", needs_id: bool = False
    ) -> None:
        self.model = model
        self.owner_id = owner_id
        self.rows: list[tuple] = []
        meta = model._meta
        columns = [f.column for f in meta.concrete_fields if f.column not in ("id", owner)]
        self.columns = columns
        quote = connection.ops.quote_name
        self.needs_id = needs_id
        prefix = ("id", owner) if self.needs_id else (owner,)
        names = ", ".join(quote(c) for c in (*prefix, *columns))
        self.sql = f"COPY {quote(meta.db_table)} ({names}) FROM STDIN"
        self._ids: Iterator[int] = iter(())

    def _next_id(self) -> int:
        value = next(self._ids, None)
        if value is None:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT nextval(pg_get_serial_sequence(%s, 'id')) FROM generate_series(1, %s)",
                    [self.model._meta.db_table, 1000],
                )
                self._ids = iter([row[0] for row in cursor.fetchall()])
            value = next(self._ids)
        return value

    def add(self, **values) -> int:
        """يعيد معرّف الصف، أو 0 لجدول لا يشير إليه غيره."""
        row_id = self._next_id() if self.needs_id else 0
        prefix = (row_id, self.owner_id) if self.needs_id else (self.owner_id,)
        self.rows.append((*prefix, *(values.pop(c) for c in self.columns)))
        if values:
            raise TypeError(f"{self.model.__name__}: {sorted(values)}")
        if len(self.rows) >= _BATCH:
            self.flush()
        return row_id

    def flush(self) -> None:
        if self.rows:
            with connection.cursor() as cursor, cursor.copy(self.sql) as copy:
                for row in self.rows:
                    copy.write_row(row)
            self.rows.clear()
