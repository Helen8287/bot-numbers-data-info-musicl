import asyncio
import aiohttp
import os
import tempfile
import time
import re
import logging

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, CommandStart
from aiogram.types.input_file import FSInputFile
from config import TOKEN, API_KEY

logging.basicConfig(level=logging.INFO)

bot = Bot(token=TOKEN)
dp = Dispatcher()
user_action = {}


def is_youtube_url(url: str) -> bool:
    youtube_patterns = [
        r'(youtube\.com/watch\?v=)',
        r'(youtu\.be/)',
        r'(youtube\.com/shorts/)'
    ]
    return any(re.search(pattern, url) for pattern in youtube_patterns)


@dp.message(CommandStart())
async def start(message: types.Message):
    await message.answer(
        "Привет! Я конвертирую видео в MP3 🎵\n\n"
        "Команды:\n"
        "/mp4 - конвертировать MP4 файл или YouTube ссылку\n"
        "/ogg - конвертировать OGG файл\n\n"
        "Поддерживаю конвертацию видео с YouTube!"
    )


@dp.message(Command("mp4"))
async def mp4(message: types.Message):
    user_action[message.from_user.id] = "mp4"
    await message.answer("Пришли MP4 файл, видео, YouTube ссылку или ссылку на mp4")


@dp.message(Command("ogg"))
async def ogg(message: types.Message):
    user_action[message.from_user.id] = "ogg"
    await message.answer("Пришли OGG файл или voice/audio")


@dp.message(F.document | F.video | F.audio | F.voice | F.text.startswith("http"))
async def handle_file(message: types.Message):
    action = user_action.get(message.from_user.id)
    if not action:
        await message.answer("Сначала выбери /mp4 или /ogg")
        return

    file_url = None
    is_youtube = False
    ext = None

    logging.info(
        "Incoming message: document=%s video=%s audio=%s voice=%s text=%s",
        bool(message.document),
        bool(message.video),
        bool(message.audio),
        bool(message.voice),
        bool(message.text),
    )

    if message.document:
        tg_file = await bot.get_file(message.document.file_id)
        file_url = f"https://api.telegram.org/file/bot{TOKEN}/{tg_file.file_path}"
        ext = message.document.file_name.split(".")[-1].lower()

    elif message.video:
        tg_file = await bot.get_file(message.video.file_id)
        file_url = f"https://api.telegram.org/file/bot{TOKEN}/{tg_file.file_path}"
        ext = "mp4"  # Telegram video обычно mp4

    elif message.audio:
        tg_file = await bot.get_file(message.audio.file_id)
        file_url = f"https://api.telegram.org/file/bot{TOKEN}/{tg_file.file_path}"
        if message.audio.file_name and "." in message.audio.file_name:
            ext = message.audio.file_name.split(".")[-1].lower()
        else:
            ext = "ogg"

    elif message.voice:
        tg_file = await bot.get_file(message.voice.file_id)
        file_url = f"https://api.telegram.org/file/bot{TOKEN}/{tg_file.file_path}"
        ext = "ogg"

    elif message.text and message.text.startswith("http"):
        file_url = message.text.strip()
        if is_youtube_url(file_url):
            is_youtube = True
            await message.answer("🎬 Обнаружена YouTube ссылка! Конвертирую в MP3...")
        else:
            ext = file_url.split('.')[-1].split('?')[0].lower()

    if not file_url:
        await message.answer("Не удалось получить файл или ссылку")
        return

    if action == "mp4" and not is_youtube and ext != "mp4":
        await message.answer(f"Для /mp4 нужен MP4 файл или YouTube ссылка. Сейчас: {ext}")
        return

    if action == "ogg" and ext != "ogg":
        await message.answer(f"Для /ogg нужен OGG файл. Сейчас: {ext}")
        return

    await message.answer("🔄 Начинаю конвертацию...")

    try:
        async with aiohttp.ClientSession() as session:
            convert_data = {
                "apikey": API_KEY,
                "file": file_url,
                "outputformat": "mp3"
            }

            async with session.post(
                "https://api.convertio.co/convert",
                json=convert_data,
                headers={"Content-Type": "application/json"}
            ) as resp:
                text = await resp.text()
                logging.info("Convert create status=%s body=%s", resp.status, text)

                result = await resp.json()

                if result.get("status") != "ok":
                    raise Exception(result.get("error", "Ошибка создания задания"))

                job_id = result.get("data", {}).get("id")
                if not job_id:
                    raise Exception("Не удалось получить ID задания")

            await message.answer(f"✅ Задание создано! ID: {job_id}")

            timeout = 300
            start_time = time.time()
            last_percent = 0

            while True:
                await asyncio.sleep(3)

                if time.time() - start_time > timeout:
                    raise Exception("Превышено время ожидания конвертации")

                async with session.get(
                    f"https://api.convertio.co/convert/{job_id}/status"
                ) as resp:
                    text = await resp.text()
                    logging.info("Convert status=%s body=%s", resp.status, text)

                    status_data = await resp.json()

                if status_data.get("status") != "ok":
                    continue

                step = status_data.get("data", {}).get("step", "")
                step_percent = status_data.get("data", {}).get("step_percent", 0)

                if step_percent - last_percent >= 25:
                    await message.answer(f"📊 Прогресс: {step_percent}%")
                    last_percent = step_percent

                if step == "finish":
                    break
                elif step == "error":
                    raise Exception(status_data.get("data", {}).get("error", "Ошибка конвертации"))

            output = status_data.get("data", {}).get("output", {})
            download_url = output.get("url")
            if not download_url:
                raise Exception("Не удалось получить ссылку для скачивания")

            await message.answer("📥 Скачиваю готовый MP3 файл...")

            async with session.get(download_url) as resp:
                if resp.status != 200:
                    raise Exception(f"Ошибка скачивания файла: {resp.status}")
                content = await resp.read()

            with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
                tmp.write(content)
                tmp_path = tmp.name

            audio_file = FSInputFile(tmp_path)

            if is_youtube:
                title = "YouTube to MP3"
                performer = "YouTube"
            else:
                title = f"Конвертировано из {action.upper()}"
                performer = "Convertio Bot"

            await bot.send_audio(
                chat_id=message.chat.id,
                audio=audio_file,
                title=title,
                performer=performer,
                caption="✅ Конвертация успешно завершена!"
            )

            os.unlink(tmp_path)
            user_action.pop(message.from_user.id, None)

            await message.answer("🎉 Готово!")

    except Exception as e:
        logging.exception("Ошибка конвертации")
        await message.answer(f"❌ Ошибка: {e}")


if __name__ == "__main__":
    print("🤖 Бот запущен...")
    asyncio.run(dp.start_polling(bot))