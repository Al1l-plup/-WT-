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

## Шрифты — `fonts/` (панель «Карта дефектов шпилек», /analytics/studs)

Те же файлы, что были у прежней карты шпилек (`app/static/stud-map/fonts/`, добавлены коммитом `4d8c138`,
взяты из `b86fb92`): подмножества кириллица и латиница в woff2, имена — как в npm-пакетах `@fontsource/*`.
Подключены в `app/templates/stud_map.html` (`@font-face`), из интернета ничего не грузится.

| Файлы | Шрифт | Лицензия |
|---|---|---|
| `manrope-{cyrillic,latin}-800-normal.woff2` | Manrope 800 (заголовки) | SIL OFL 1.1 (`fonts/Manrope.OFL.txt`) |
| `ibm-plex-sans-{cyrillic,latin}-{400,600}-normal.woff2` | IBM Plex Sans 400/600 (текст) | SIL OFL 1.1 (`fonts/IBM-Plex.LICENSE.txt`) |
| `ibm-plex-mono-{cyrillic,latin}-600-normal.woff2` | IBM Plex Mono 600 (номера и числа) | SIL OFL 1.1 (`fonts/IBM-Plex.LICENSE.txt`) |

SHA-256:
```
4818E0650475F0FA4D39453E9B803F294F9F941E8706E3D7CC74D047E4A7B936  manrope-cyrillic-800-normal.woff2
7ECBEBB094BD41A98BA1D4CE1AB4727D961EE34B3D468091EEA5E8F55A15B30C  manrope-latin-800-normal.woff2
256A64D552A75E70BBDF8682CC29FD95529A2B259FC6D90D90F33EC4E773258B  ibm-plex-sans-cyrillic-400-normal.woff2
BF8055C9352A488EDF74D5CD560E64EFC8BD74F7698B72B92B083FDB2EA3A516  ibm-plex-sans-latin-400-normal.woff2
73DDB2904A17E14F2CB197A510E2773D4E2948DD3BC357B2EC6EA36FA29A1359  ibm-plex-sans-cyrillic-600-normal.woff2
5C59D03BF4B381D25AD6793E7119AFE085C8DA24AD06D9808432BD503AC1C9EF  ibm-plex-sans-latin-600-normal.woff2
FDBC0724B0C45EA090DA31599E892FB8C85A2C2F49A0624E5DB623B4839D47AB  ibm-plex-mono-cyrillic-600-normal.woff2
B1EA9B3C9E75F70B82D44041CB470FCD07A8A5835D82982C8AD8DF20BA5FA4C4  ibm-plex-mono-latin-600-normal.woff2
```
