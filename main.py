import asyncio
import aiohttp
import os
import tempfile
import time
import re
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command, CommandStart
from aiogram.types.input_file import FSInputFile
from config import TOKEN, API_KEY

bot = Bot(token=TOKEN)
dp = Dispatcher()
user_action = {}


# Функция для проверки YouTube ссылки
def is_youtube_url(url):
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
    await message.answer("Пришли MP4 файл, YouTube ссылку или ссылку на видео")


@dp.message(Command("ogg"))
async def ogg(message: types.Message):
    user_action[message.from_user.id] = "ogg"
    await message.answer("Пришли OGG файл")


@dp.message(lambda m: m.document or (m.text and m.text.startswith("http")))
async def handle_file(message: types.Message):
    action = user_action.get(message.from_user.id)
    if not action:
        await message.answer("Сначала выбери /mp4 или /ogg")
        return

    # Получаем URL файла
    file_url = None
    is_youtube = False

    if message.document:
        file = await bot.get_file(message.document.file_id)
        file_url = f"https://api.telegram.org/file/bot{TOKEN}/{file.file_path}"
        ext = message.document.file_name.split('.')[-1].lower()

        # Проверяем соответствие формата
        if action == "mp4" and ext != "mp4":
            await message.answer(f"Нужен файл MP4, а вы отправили {ext.upper()}")
            return
        elif action == "ogg" and ext != "ogg":
            await message.answer(f"Нужен файл OGG, а вы отправили {ext.upper()}")
            return

    elif message.text and message.text.startswith("http"):
        file_url = message.text.strip()

        # Проверяем YouTube ссылку
        if is_youtube_url(file_url):
            is_youtube = True
            await message.answer("🎬 Обнаружена YouTube ссылка! Конвертирую в MP3...")
        else:
            # Для обычных ссылок проверяем расширение
            ext = file_url.split('.')[-1].split('?')[0].lower()
            if action == "mp4" and ext != "mp4":
                await message.answer(f"Для обычных ссылок нужен MP4 файл. Вы отправили: {ext.upper()}")
                return

    await message.answer("🔄 Начинаю конвертацию... Это может занять некоторое время.")

    try:
        async with aiohttp.ClientSession() as session:
            # Создаем задание на конвертацию согласно документации Convertio
            # Формат: {"apikey": "API_KEY", "file": "URL", "outputformat": "mp3"}
            convert_data = {
                "apikey": API_KEY,
                "file": file_url,
                "outputformat": "mp3"
            }

            # Отправляем POST запрос на создание конвертации
            async with session.post(
                    "http://api.convertio.co/convert",
                    json=convert_data,
                    headers={"Content-Type": "application/json"}
            ) as resp:
                result = await resp.json()

                # Проверяем ответ
                if result.get("status") != "ok":
                    error_msg = result.get("error", "Неизвестная ошибка")
                    raise Exception(f"Ошибка создания задания: {error_msg}")

                job_id = result.get("data", {}).get("id")
                if not job_id:
                    raise Exception("Не удалось получить ID задания")

                await message.answer(f"✅ Задание создано! ID: {job_id}\n⏳ Конвертирую...")

            # Ожидаем завершения конвертации
            timeout = 300  # 5 минут
            start_time = time.time()
            last_percent = 0

            while True:
                await asyncio.sleep(3)

                # Проверка таймаута
                if time.time() - start_time > timeout:
                    raise Exception("Превышено время ожидания конвертации")

                # Получаем статус задания
                async with session.get(
                        f"http://api.convertio.co/convert/{job_id}/status"
                ) as resp:
                    status_data = await resp.json()

                    if status_data.get("status") != "ok":
                        continue

                    step = status_data.get("data", {}).get("step", "")
                    step_percent = status_data.get("data", {}).get("step_percent", 0)

                    # Показываем прогресс каждые 25%
                    if step_percent - last_percent >= 25:
                        await message.answer(f"📊 Прогресс: {step_percent}%")
                        last_percent = step_percent

                    # Проверяем завершение
                    if step == "finish":
                        break
                    elif step == "error":
                        error_msg = status_data.get("data", {}).get("error", "Неизвестная ошибка")
                        raise Exception(f"Конвертация не удалась: {error_msg}")

            # Получаем URL сконвертированного файла
            async with session.get(
                    f"http://api.convertio.co/convert/{job_id}/status"
            ) as resp:
                status_data = await resp.json()

                if status_data.get("status") != "ok":
                    raise Exception("Не удалось получить информацию о файле")

                # URL для скачивания находится в data.output.url
                output = status_data.get("data", {}).get("output", {})
                download_url = output.get("url")

                if not download_url:
                    raise Exception("Не удалось получить ссылку для скачивания")

            # Скачиваем файл
            await message.answer("📥 Скачиваю готовый MP3 файл...")

            async with session.get(download_url) as resp:
                if resp.status != 200:
                    raise Exception(f"Ошибка скачивания файла: {resp.status}")
                content = await resp.read()

            # Сохраняем временный файл
            with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
                tmp.write(content)
                tmp_path = tmp.name

            # Отправляем аудио файл
            audio_file = FSInputFile(tmp_path)

            # Формируем название для файла
            if is_youtube:
                title = "YouTube to MP3"
                performer = "YouTube"
            else:
                title = f"Конвертировано из {action.upper()}"
                performer = "Convertio Bot"

            await bot.send_audio(
                message.chat.id,
                audio_file,
                title=title,
                performer=performer,
                caption="✅ Конвертация успешно завершена!"
            )

            # Удаляем временный файл
            os.unlink(tmp_path)

            # Очищаем action пользователя
            if message.from_user.id in user_action:
                del user_action[message.from_user.id]

            await message.answer("🎉 Готово! Файл успешно сконвертирован в MP3.")

    except Exception as e:
        error_message = f"❌ Ошибка: {str(e)}"
        await message.answer(error_message)
        print(f"Ошибка конвертации: {e}")

        # Дополнительная информация для отладки
        if "API key" in str(e).lower() or "apikey" in str(e).lower():
            await message.answer("⚠️ Проблема с API ключом. Проверьте настройки в файле config.py")
        elif "youtube" in str(e).lower():
            await message.answer("⚠️ Проблема с YouTube ссылкой. Проверьте правильность URL")


if __name__ == "__main__":
    print("🤖 Бот запущен...")
    print(f"🔑 API Key: {API_KEY[:10]}... (первые 10 символов)")
    print("📡 Ожидание сообщений...")
    asyncio.run(dp.start_polling(bot))