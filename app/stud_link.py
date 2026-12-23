"""Реестр цеха по ссылке SharePoint: «Шпильки» → «Журнал» → «Дополнительно» → «Загрузить из Excel».

Файл читает сервер: браузеру чужой сайт содержимое не отдаёт. Поэтому адрес — только https и только
*.sharepoint.com, на каждом переходе: иначе через эту форму сервер можно было бы послать по любому адресу сети цеха.
Нужна ссылка «Поделиться» (…sharepoint.com/:x:/…), открытая без входа. Сама ссылка даёт доступ к файлу — в коде,
базе и логах сайта её нет, её помнит только браузер того, кто её вставил.

Реестр — около 30 МБ, почти всё — фото. Из цеха до SharePoint бывает 0,1 МБ/с, целиком файл шёл бы минуты, поэтому
он читается кусками: таблицы — меньше мегабайта, фото — только нужные и сразу в несколько потоков."""
import http.client
import io
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from urllib.parse import urljoin, urlsplit

from app.stud_history import BadRegister

HOST = '.sharepoint.com'
BLOCK = 128 * 1024
TIMEOUT, TRIES = 12, 3                   # секунд на ответ; связь замирает — кусок спрашиваем заново
DEADLINE = 120                           # секунд на весь файл
THREADS = 8

_BY_HAND = 'скачайте реестр и выберите файл'
_BAD_LINK = 'Нужна ссылка «Поделиться» из SharePoint: https://….sharepoint.com/:x:/…'
_CLOSED = f'По ссылке просят вход — откройте доступ по ссылке или {_BY_HAND}'
_NO_NET = f'Сервер не достал реестр по ссылке — повторите или {_BY_HAND}'
_CHANGED = 'Реестр сейчас меняют — повторите'


def _ours(url):
    try:
        u = urlsplit(url)
        return u.scheme == 'https' and (u.hostname or '').endswith(HOST) and u.port in (None, 443) and not u.username
    except ValueError:
        return False


class _SharePointOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _ours(urljoin(req.full_url, newurl)) or '/_layouts/15/authenticate' in newurl.lower():
            raise BadRegister(_CLOSED)                        # чаще всего — страница входа Microsoft
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener():
    """open(адрес, с, по) → ответ с байтами файла; в тестах подменяется."""
    o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()), _SharePointOnly)
    return lambda url, start, end: o.open(urllib.request.Request(
        url, headers={'User-Agent': 'Mozilla/5.0', 'Range': f'bytes={start}-{end}'}), timeout=TIMEOUT)


class Register(io.RawIOBase):
    """Файл по ссылке как обычный открытый файл: читают место — приходит только этот кусок."""

    def __init__(self, url, limit):
        self._open, self._url, self._until = _opener(), url, time.monotonic() + DEADLINE
        self._blocks, self._pos, self._size, self._tag = {}, 0, None, None
        self._load(0)
        if self._size > limit:
            raise BadRegister(f'Файл больше {limit >> 20} МБ')

    def _load(self, n):
        if n not in self._blocks:
            self._blocks[n] = self._ask(n)

    def _ask(self, n):
        for left in reversed(range(TRIES)):
            try:
                with self._open(self._url, n * BLOCK, (n + 1) * BLOCK - 1) as r:
                    m = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', r.headers.get('Content-Range') or '')
                    if r.status != 206 or not m or int(m[1]) != n * BLOCK:
                        raise BadRegister(_CLOSED)            # вместо файла — страница
                    size, tag = int(m[3]), r.headers.get('ETag')
                    if self._size is None:
                        self._size, self._tag, self._url = size, tag, r.geturl()
                    elif (size, tag) != (self._size, self._tag):
                        raise BadRegister(_CHANGED)           # куски разных версий склеивать нельзя
                    data = r.read()
                    if len(data) == int(m[2]) - int(m[1]) + 1:
                        return data
            except urllib.error.HTTPError as e:
                if e.code < 500 and e.code != 429:
                    raise BadRegister(_CLOSED if e.code in (401, 403) else
                                      f'SharePoint не отдал файл (код {e.code}) — проверьте ссылку или {_BY_HAND}') from e
            except (OSError, http.client.HTTPException):      # нет сети, обрыв, сертификат
                pass
            if not left or time.monotonic() > self._until:
                raise BadRegister(_NO_NET)

    def prefetch(self, spans):
        """Места файла [(с, по)], которые сейчас понадобятся, — разом, в несколько потоков."""
        need = sorted({n for a, b in spans for n in range(a // BLOCK, (min(b, self._size) - 1) // BLOCK + 1)} - set(self._blocks))
        with ThreadPoolExecutor(THREADS) as pool:
            list(pool.map(self._load, need))

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._pos

    def seek(self, offset, whence=io.SEEK_SET):
        self._pos = max(0, offset + {io.SEEK_SET: 0, io.SEEK_CUR: self._pos, io.SEEK_END: self._size}[whence])
        return self._pos

    def readinto(self, buf):
        done, want = 0, min(len(buf), max(0, self._size - self._pos))
        while done < want:
            n, at = divmod(self._pos, BLOCK)
            self._load(n)
            part = self._blocks[n][at:at + want - done]
            buf[done:done + len(part)] = part
            done += len(part)
            self._pos += len(part)
        return done


def fetch(link, limit):
    """Реестр по ссылке — открытый файл, не больше limit байт. Не вышло — BadRegister с текстом для человека (может
    прийти и позже, при чтении)."""
    link = (link or '').strip()
    if not _ours(link) or not urlsplit(link).path.startswith('/:x:/'):
        raise BadRegister(_BAD_LINK)
    u = urlsplit(link)
    return Register(f'https://{u.hostname}{u.path}?download=1', limit)
