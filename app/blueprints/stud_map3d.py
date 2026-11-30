"""3D-карта шпилек по CAD: точные места шпилек цеха на облегчённых моделях кузовов (CS55p, A13T, A01 …).

* /studs/3d                      — страница карты. Ссылка на модель и участок: /studs/3d#A13T-FF,
                                   /studs/3d#A01-RF-60 (грузятся только узлы участка).
* /studs/3d/data/<модель>/<файл> — данные модели из папки данных сервера data/studmap3d/<модель>/
                                   (НЕ в git — модели сделаны из CAD кузовов OEM): studs.json, catalog.json,
                                   models/<узел>.glb. Другие файлы папки не отдаются.
* /studs/3d/js/<файл>            — код карты (app/static/studmap3d.js) и three.js (app/static/vendor/three-r180/),
                                   сжатые gzip на лету: на телефон идёт ~0,3 МБ вместо ~1 МБ.

Модели не загружаются через сайт: папку studmap3d кладут в папку данных сервера. Новая модель — новая
подпапка; список моделей и хеши файлов (для кеша телефонов) сайт считает сам, когда файлы поменялись.
Доступ — как у раздела «Шпильки» (app/permissions.py: blueprint stud_map3d → studs).
"""
import gzip
import hashlib
import json
import os
import re
import threading

from flask import Blueprint, Response, abort, current_app, render_template, request, send_from_directory

bp = Blueprint('stud_map3d', __name__)

ORDER = ('CS55p', 'A13T', 'A01', 'P01')        # Changan, Chery, GWM — порядок кнопок моделей
_MODEL = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$')
_GLB = re.compile(r'^models/[A-Za-z0-9][A-Za-z0-9_-]{0,31}\.glb$')
_JS = re.compile(r'^(studmap3d\.js|vendor/three-r180/[A-Za-z0-9_./-]+\.js)$')
_lock = threading.Lock()
_index_cache = {}          # папка данных → (подпись файлов, список моделей)
_gz_cache = {}             # путь → ((mtime, size), сжатые байты)


def data_dir():
    """data/studmap3d/ рядом с БД (в тестах — во временной папке)."""
    return os.path.join(os.path.dirname(current_app.config['DB_PATH']), 'studmap3d')


def _sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha1(f.read()).hexdigest()[:10]


def _signature(root):
    """(путь, mtime, размер) всех файлов моделей — список пересчитывается, только когда они поменялись."""
    sig = []
    for m in sorted(os.listdir(root)):
        d = os.path.join(root, m)
        if not (_MODEL.match(m) and os.path.isfile(os.path.join(d, 'studs.json'))):
            continue
        md = os.path.join(d, 'models')
        glbs = ['models/' + n for n in sorted(os.listdir(md)) if n.endswith('.glb')] if os.path.isdir(md) else []
        for rel in ['studs.json', 'catalog.json'] + glbs:
            p = os.path.join(d, rel)
            if os.path.isfile(p):
                st = os.stat(p)
                sig.append((m, rel, st.st_mtime_ns, st.st_size))
    return tuple(sig)


def build_index(root):
    """Модели из папки данных: {'order': [...], 'models': {код: {title, brand, assemblies, models: {узел: хеш},
    catalog, studs, stations}}, 'skipped': {код: причина}} — как window.STUDMAP_INDEX у карты."""
    index = {'order': [], 'models': {}, 'skipped': {}}
    if not os.path.isdir(root):
        return index
    found = [m for m in os.listdir(root) if _MODEL.match(m) and os.path.isfile(os.path.join(root, m, 'studs.json'))]
    for m in [k for k in ORDER if k in found] + sorted(k for k in found if k not in ORDER):
        d = os.path.join(root, m)
        try:
            with open(os.path.join(d, 'studs.json'), encoding='utf-8') as f:
                s = json.load(f)
            asm = s['assemblies']
            missing = [a['k'] for a in asm if not (_MODEL.match(a['k']) and os.path.isfile(os.path.join(d, 'models', a['k'] + '.glb')))]
            if missing or not os.path.isfile(os.path.join(d, 'catalog.json')):
                index['skipped'][m] = 'нет файлов: ' + ', '.join(['models/' + k + '.glb' for k in missing] or ['catalog.json'])
                continue
            index['models'][m] = {
                'title': s.get('title', m), 'brand': s.get('brand', ''), 'assemblies': asm,
                'models': {a['k']: _sha(os.path.join(d, 'models', a['k'] + '.glb')) for a in asm},
                'catalog': _sha(os.path.join(d, 'catalog.json')), 'studs': _sha(os.path.join(d, 'studs.json')),
                'stations': {k: v['asm'] for k, v in s['stations'].items()}}
            index['order'].append(m)
        except (OSError, ValueError, KeyError, TypeError) as e:
            index['skipped'][m] = f'studs.json не читается: {e}'
    return index


def _index():
    root = data_dir()
    sig = _signature(root) if os.path.isdir(root) else ()
    with _lock:
        hit = _index_cache.get(root)
        if hit and hit[0] == sig:
            return hit[1]
    index = build_index(root)
    for m, why in index['skipped'].items():
        current_app.logger.warning('3D-карта шпилек: модель %s пропущена: %s', m, why)
    with _lock:
        _index_cache[root] = (sig, index)
    return index


def _send_gz(folder, fname, mimetype, max_age):
    """Файл как есть или сжатым gzip (если браузер принимает): сжатие — один раз на версию файла."""
    path = os.path.join(folder, fname)
    if 'gzip' not in request.headers.get('Accept-Encoding', ''):
        return send_from_directory(folder, fname, mimetype=mimetype, max_age=max_age)
    st = os.stat(path)
    key = (st.st_mtime_ns, st.st_size)
    with _lock:
        hit = _gz_cache.get(path)
    if not hit or hit[0] != key:
        with open(path, 'rb') as f:
            hit = (key, gzip.compress(f.read(), 6))
        with _lock:
            _gz_cache[path] = hit
    resp = Response(hit[1], mimetype=mimetype)
    resp.headers['Content-Encoding'] = 'gzip'
    resp.headers['Vary'] = 'Accept-Encoding'
    resp.cache_control.public = True
    resp.cache_control.max_age = max_age
    return resp


@bp.route('/studs/3d')
def page():
    index = _index()
    return render_template('stud_map3d.html', index={'order': index['order'], 'models': index['models']})


@bp.route('/studs/3d/data/<model>/<path:fname>')
def data_file(model, fname):
    """studs.json, catalog.json и models/<узел>.glb модели. В ссылке карты всегда ?v=<хеш> — файл можно
    кешировать надолго; без ?v= — проверять каждый раз."""
    if not _MODEL.match(model) or not (fname in ('studs.json', 'catalog.json') or _GLB.match(fname)):
        abort(404)
    folder = os.path.join(data_dir(), model)
    if not os.path.isfile(os.path.join(folder, fname)):
        abort(404)
    max_age = 31536000 if request.args.get('v') else 0
    if fname.endswith('.json'):
        resp = _send_gz(folder, fname, 'application/json', max_age)
    else:
        resp = send_from_directory(folder, fname, mimetype='model/gltf-binary', max_age=max_age)
    if not max_age:
        resp.headers['Cache-Control'] = 'no-cache'
    return resp


@bp.route('/studs/3d/js/<path:fname>')
def js_file(fname):
    """Код карты и three.js из app/static — со сжатием. three.js лежит в папке с версией (vendor/three-r180),
    код карты подключается с ?v=N: оба кешируются надолго."""
    if not _JS.match(fname) or '..' in fname.split('/'):
        abort(404)
    folder = current_app.static_folder
    if not os.path.isfile(os.path.join(folder, fname)):
        abort(404)
    return _send_gz(folder, fname, 'text/javascript', 31536000)
