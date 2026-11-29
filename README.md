# Sunclo

<p align="center">
  <b>Музыкальный плеер, чарты, караоке и саундборд для Windows, Linux, iOS и Android</b>
</p>

<p align="center">
  <a href="https://music.satanicvpn.xyz/download">Скачать Sunclo</a> ·
  <a href="https://music.satanicvpn.xyz/app">Веб-версия (iOS / Android)</a> ·
  <a href="https://t.me/sunclo_music">Telegram-канал</a>
</p>

![Интерфейс Sunclo](assets/preview.png)

## Возможности
- **Чарты и «Моя Волна · Для тебя»** — Топ России, мировой топ, Фонк, Электроника и персональные рекомендации.
- **Все платформы в одном аккаунте** — Windows, Linux, iOS и Android (PWA) с автоматической синхронизацией плейлистов, любимых треков, статистики прослушивания и аватарок.
- **Локалка и саундборд** — свои MP3/WAV, глобальные горячие клавиши и вывод на 2-е аудиоустройство (например, VB-Cable для Discord и игр).
- **Игровой HUD и караоке** — компактный оверлей поверх игр и синхронизированный текст песни (LRC) на ПК и телефонах.
- **Страница песни** — клик по обложке или названию открывает выдвижную панель с большой обложкой, информацией и текстом.
- **Друзья и общие плейлисты** — собирайте плейлисты вместе с друзьями.
- **Discord Rich Presence** — отображение текущего трека, обложки и таймлайна в Discord.

## Запуск из исходников

Требуется **Python 3.11+**:

```bash
git clone https://github.com/workaruva/sunclo.git
cd sunclo
pip install -r requirements.txt
python soundboard.py
```

## Сборка исполняемого файла

### Windows (`Sunclo.exe`)
```powershell
pip install pyinstaller
python -m PyInstaller --noconfirm --clean --noupx --onefile --windowed --name Sunclo --icon app_icon.ico --version-file version_info.txt soundboard.py
```

### Linux (`Sunclo-linux`)
```bash
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed --name Sunclo-linux \
  --hidden-import=spotify_ui --hidden-import=cloud_client --hidden-import=stats_store \
  --hidden-import=yt_dlp --hidden-import=pygame soundboard.py
```

Готовые сборки также создаются автоматически через **GitHub Actions** (см. `.github/workflows/build.yml`).

## Лицензия
Проект распространяется под лицензией **GNU General Public License v3.0 (GPL-3.0)** — подробнее в файле [LICENSE](LICENSE).
