# Сторонние библиотеки (лежат в проекте, интернет телефонам не нужен)

| Файл | Что | Версия | Откуда | Лицензия |
|---|---|---|---|---|
| `jsQR.js` | чтение QR с фото на вкладке «Шпильки» (VIN с контрольной карты) | 1.4.0 | https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.js | Apache-2.0 (`jsQR.LICENSE.txt`) |

SHA-256 `jsQR.js`: `BC40C8A15196236B2314DB0856F72CA0B49980CD5413B8C852A7349F5FEE0859`

## three.js r180 — `three-r180/` (3D-карта шпилек по CAD, /studs/3d)

Модули ES как есть из npm-пакета `three@0.180.0` (без сборки; страница подключает их через importmap,
сайт отдаёт их сжатыми через `/studs/3d/js/...`). Папка с версией в имени — файлы кешируются надолго;
новая версия three.js — новая папка `three-rNNN/` и правка importmap в `app/templates/stud_map3d.html`.

| Файл | Откуда (`npm i three@0.180.0`) | Лицензия |
|---|---|---|
| `three.module.min.js`, `three.core.min.js` | `build/` | MIT (`three.LICENSE.txt`) |
| `addons/controls/OrbitControls.js` | `examples/jsm/controls/` | MIT (`three.LICENSE.txt`) |
| `addons/loaders/GLTFLoader.js` | `examples/jsm/loaders/` | MIT (`three.LICENSE.txt`) |
| `addons/utils/BufferGeometryUtils.js` | `examples/jsm/utils/` | MIT (`three.LICENSE.txt`) |
| `addons/libs/meshopt_decoder.module.js` | `examples/jsm/libs/` (meshoptimizer, © Arseny Kapoulkine) | MIT (в шапке файла) |

SHA-256:
```
61BA0DF005B05991361D040D8FF670E1AADFD0CE7AEEBD1FDB0725957A8957DE  three.core.min.js
E2B5EE6BCCD38FD6D8A2428546B83C5F2426D84B152EF82BE8055556E3B40EB6  three.module.min.js
B97879C748170BAADEB3FB84CEA1FFDF4674E283DC06042F34E2ACB95A76042C  addons/controls/OrbitControls.js
67AC5551FDAFA6E349BD80C8F8E5E39C136D6B2FB1AD647DB9ABB21DC86F9E4A  addons/loaders/GLTFLoader.js
FDA7E946B8E0B5AB39B779206589E7A1079A22EB24EFB89D7223E03FDFB1F751  addons/utils/BufferGeometryUtils.js
784315B6959C85459EAB77F51776158CC381D7E7D77B919FF7C4935F088A7C5C  addons/libs/meshopt_decoder.module.js
```
