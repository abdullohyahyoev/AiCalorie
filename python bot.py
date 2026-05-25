import torch
from transformers import BlipProcessor, BlipForConditionalGeneration
from PIL import Image
import io
import json
import os
import threading
import requests
from datetime import date
from collections import defaultdict
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes

# ========== Keep-Alive сервер для Render ==========
app = Flask(__name__)

@app.route('/')
def home():
    return "🤖 Бот для подсчёта калорий работает 24/7!"

@app.route('/health')
def health():
    return "OK", 200

def run_keep_alive():
    """Запускает Flask сервер для Keep-Alive"""
    app.run(host='0.0.0.0', port=8080)

# Запускаем keep-alive в отдельном потоке
keep_alive_thread = threading.Thread(target=run_keep_alive)
keep_alive_thread.start()

# ========== ТОКЕН ==========
TELEGRAM_TOKEN = os.environ.get("BOT_TOKEN", "8900524191:AAFKaDo_BKAp5CmwYZC46nZQhEk4tzUAryk")

# ========== БАЗА ПРОДУКТОВ ==========
FOOD_DATABASE = {
    "рис с курицей": {
        "keywords": ["рис с курицей", "chicken rice", "rice with chicken", "курица с рисом"],
        "calories": 250, "protein": 18, "fat": 8, "carbs": 28, "cuisine": "🍚 Основное", "emoji": "🍚"
    },
    "рис с мясом": {
        "keywords": ["рис с мясом", "meat rice", "rice with meat", "мясо с рисом", "rice and meat"],
        "calories": 280, "protein": 20, "fat": 10, "carbs": 30, "cuisine": "🍚 Основное", "emoji": "🍚"
    },
    "яблоко": {
        "keywords": ["яблоко", "apple", "яблоки", "apples"],
        "calories": 52, "protein": 0.5, "fat": 0.2, "carbs": 14, "cuisine": "🍎 Фрукты", "emoji": "🍎"
    },
    "банан": {
        "keywords": ["банан", "banana", "бананы", "bananas"],
        "calories": 89, "protein": 1, "fat": 0.3, "carbs": 23, "cuisine": "🍎 Фрукты", "emoji": "🍌"
    },
    "курица": {
        "keywords": ["курица", "chicken", "куриное филе"],
        "calories": 165, "protein": 31, "fat": 3.5, "carbs": 0, "cuisine": "🍖 Мясо", "emoji": "🍗"
    },
    "гречка": {
        "keywords": ["гречка", "гречневая", "buckwheat"],
        "calories": 110, "protein": 4, "fat": 1, "carbs": 23, "cuisine": "🍚 Гарниры", "emoji": "🍚"
    },
    "овсянка": {
        "keywords": ["овсянка", "овсяная", "oatmeal", "porridge"],
        "calories": 80, "protein": 3, "fat": 2, "carbs": 14, "cuisine": "🌾 Завтрак", "emoji": "🥣"
    },
    "суп куриный": {
        "keywords": ["суп", "soup", "куриный суп", "chicken soup"],
        "calories": 55, "protein": 4, "fat": 2, "carbs": 6, "cuisine": "🥣 Супы", "emoji": "🥣"
    },
    "пицца": {
        "keywords": ["пицца", "pizza"],
        "calories": 280, "protein": 12, "fat": 10, "carbs": 35, "cuisine": "🇮🇹 Итальянская", "emoji": "🍕"
    },
    "бургер": {
        "keywords": ["бургер", "burger", "гамбургер"],
        "calories": 350, "protein": 18, "fat": 20, "carbs": 30, "cuisine": "🇺🇸 Американская", "emoji": "🍔"
    },
}

# ========== ДАННЫЕ ПОЛЬЗОВАТЕЛЕЙ ==========
USER_DATA_FILE = "user_data.json"

def load_data():
    if os.path.exists(USER_DATA_FILE):
        with open(USER_DATA_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_data(data):
    with open(USER_DATA_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

user_db = load_data()

# ========== ФУНКЦИИ ==========
def find_dish(description):
    desc_lower = description.lower()
    best_match = None
    best_data = None
    best_score = 0
    
    for dish, data in FOOD_DATABASE.items():
        for keyword in data["keywords"]:
            if keyword in desc_lower:
                score = len(keyword)
                if score > best_score:
                    best_score = score
                    best_match = dish
                    best_data = data
    return best_match, best_data

def get_advice(calories):
    if calories < 100:
        return "🌱 Отличный низкокалорийный выбор!"
    elif calories < 200:
        return "👍 Умеренная калорийность, хороший вариант"
    elif calories < 350:
        return "⚠️ Средняя калорийность, не злоупотребляй"
    else:
        return "⚡ Высококалорийно, лучше съесть в первой половине дня"

def get_progress_bar(current, target, width=10):
    if target <= 0:
        return "⬜" * width
    ratio = min(1, current / target)
    filled = int(ratio * width)
    return "🟢" * filled + "⬜" * (width - filled)

# ========== МОДЕЛЬ ==========
print("🚀 Загрузка модели...")
processor = BlipProcessor.from_pretrained("Salesforce/blip-image-captioning-base")
model = BlipForConditionalGeneration.from_pretrained("Salesforce/blip-image-captioning-base")
print("✅ Модель загружена!")

# ========== ГЛАВНОЕ МЕНЮ ==========
def get_main_menu():
    keyboard = [
        [InlineKeyboardButton("📸 Отправить фото", callback_data="photo_action")],
        [InlineKeyboardButton("📋 Мой план", callback_data="plan")],
        [InlineKeyboardButton("📊 Статистика", callback_data="stats")],
        [InlineKeyboardButton("💧 Трекер воды", callback_data="water")],
        [InlineKeyboardButton("❓ Помощь", callback_data="help")]
    ]
    return InlineKeyboardMarkup(keyboard)

# ========== ОБРАБОТЧИК ФОТО ==========
async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = await update.message.reply_text("🔍 Анализирую фото... ⏳")
    
    try:
        photo = await update.message.photo[-1].get_file()
        photo_bytes = await photo.download_as_bytearray()
        image = Image.open(io.BytesIO(photo_bytes)).convert('RGB')
        inputs = processor(image, return_tensors="pt")
        
        with torch.no_grad():
            out = model.generate(**inputs, max_length=100)
        description = processor.decode(out[0], skip_special_tokens=True)
        
        dish_name, dish_data = find_dish(description)
        
        if dish_data:
            calories = dish_data["calories"]
            bar = get_progress_bar(calories, 350)
            
            response = f"""
{dish_data['emoji']} **{dish_name.upper()}** {dish_data['emoji']}

{bar}
🔥 **{calories} ккал** на 100г
🥩 Белки: {dish_data['protein']}г
🧈 Жиры: {dish_data['fat']}г
🍚 Углеводы: {dish_data['carbs']}г
🌍 {dish_data['cuisine']}

💡 {get_advice(calories)}

✅ Добавлено в дневник!
"""
            await msg.edit_text(response, parse_mode="Markdown", reply_markup=get_main_menu())
            
            # Сохраняем в историю
            user_id = str(update.effective_user.id)
            if user_id not in user_db:
                user_db[user_id] = {"history": [], "total_calories": 0, "meals": 0, "water": 0}
            
            user_db[user_id]["history"].append({
                "date": str(date.today()),
                "dish": dish_name,
                "calories": calories,
                "description": description
            })
            user_db[user_id]["total_calories"] = user_db[user_id].get("total_calories", 0) + calories
            user_db[user_id]["meals"] = user_db[user_id].get("meals", 0) + 1
            save_data(user_db)
        else:
            await msg.edit_text(
                f"🤔 **Не могу определить блюдо**\n\n"
                f"📝 Распознано: {description}\n\n"
                f"💡 Добавь вручную: /add <название> <калории>\n"
                f"📌 Пример: /add рис с курицей 250",
                parse_mode="Markdown",
                reply_markup=get_main_menu()
            )
    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {str(e)[:100]}", reply_markup=get_main_menu())

# ========== КОМАНДЫ ==========
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🍽️ **ДОБРО ПОЖАЛОВАТЬ!** 🍽️\n\n"
        "📸 **Отправь мне фото еды** - я определю блюдо и калории!\n\n"
        "📋 **Команды:**\n"
        "/stats - статистика\n"
        "/water <мл> - добавить воду\n"
        "/add - добавить продукт\n\n"
        "🔥 **Погнали! Отправляй фото!**",
        parse_mode="Markdown",
        reply_markup=get_main_menu()
    )

async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = str(update.effective_user.id)
    user = user_db.get(user_id, {})
    history = user.get("history", [])
    
    if not history:
        await update.message.reply_text("📊 Пока нет данных. Отправь фото еды!", reply_markup=get_main_menu())
        return
    
    today = str(date.today())
    today_meals = [m for m in history if m.get("date") == today]
    today_calories = sum(m.get("calories", 0) for m in today_meals)
    water_today = user.get("water", 0)
    
    bar = get_progress_bar(today_calories, 2000)
    water_bar = get_progress_bar(water_today, 2000)
    
    await update.message.reply_text(
        f"📊 **ТВОЯ СТАТИСТИКА**\n\n"
        f"**Сегодня:**\n"
        f"{bar}\n"
        f"🔥 Калорий: {today_calories}/2000\n"
        f"{water_bar}\n"
        f"💧 Воды: {water_today}/2000 мл\n\n"
        f"**Всего:**\n"
        f"📝 Блюд: {user.get('meals', 0)}\n"
        f"🔥 Калорий: {user.get('total_calories', 0)}",
        parse_mode="Markdown",
        reply_markup=get_main_menu()
    )

async def water_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = str(update.effective_user.id)
    if user_id not in user_db:
        user_db[user_id] = {"history": [], "total_calories": 0, "meals": 0, "water": 0}
    
    if context.args and context.args[0].isdigit():
        amount = int(context.args[0])
        user_db[user_id]["water"] = user_db[user_id].get("water", 0) + amount
        save_data(user_db)
        await update.message.reply_text(f"✅ Добавлено {amount} мл воды!\n\n💧 Всего сегодня: {user_db[user_id]['water']}/2000 мл", reply_markup=get_main_menu())
    else:
        await update.message.reply_text("📝 /water <мл>\nПример: /water 500", reply_markup=get_main_menu())

async def add_food_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) >= 2:
        name = " ".join(context.args[:-1]).lower()
        try:
            calories = int(context.args[-1])
            FOOD_DATABASE[name] = {
                "keywords": [name],
                "calories": calories,
                "protein": round(calories * 0.1, 1),
                "fat": round(calories * 0.08, 1),
                "carbs": round(calories * 0.15, 1),
                "cuisine": "👤 Пользовательское",
                "emoji": "🍽️"
            }
            await update.message.reply_text(f"✅ Добавлено: {name} - {calories} ккал/100г", reply_markup=get_main_menu())
        except ValueError:
            await update.message.reply_text("❌ Калории должны быть числом!", reply_markup=get_main_menu())
    else:
        await update.message.reply_text(
            "📝 /add <название> <калории>\nПример: /add рис с курицей 250",
            reply_markup=get_main_menu()
        )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📚 **ПОМОЩЬ**\n\n"
        "📸 **Отправь фото еды** - распознавание\n\n"
        "📝 **Команды:**\n"
        "/stats - статистика\n"
        "/water <мл> - добавить воду\n"
        "/add - добавить продукт\n\n"
        "🌍 Что распознаю: рис, курица, яблоки, бананы, супы, пицца, бургеры",
        parse_mode="Markdown",
        reply_markup=get_main_menu()
    )

# ========== ОБРАБОТЧИКИ КНОПОК ==========
async def photo_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.edit_message_text(
        "📸 **Отправь мне фото еды!**\n\nЖду твоё фото! ⬇️",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("◀️ Назад", callback_data="back")
        ]])
    )

async def plan_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.edit_message_text(
        "📋 **ПЛАН ПИТАНИЯ**\n\n"
        "🍳 Завтрак: Овсянка с бананом (350 ккал)\n"
        "🥗 Обед: Суп + Рис с курицей (650 ккал)\n"
        "🍎 Полдник: Яблоко (52 ккал)\n"
        "🍽️ Ужин: Рыба с овощами (500 ккал)",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("◀️ Назад", callback_data="back")
        ]])
    )

async def stats_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = str(query.from_user.id)
    user = user_db.get(user_id, {})
    water_today = user.get("water", 0)
    water_bar = get_progress_bar(water_today, 2000)
    
    await query.edit_message_text(
        f"📊 **СТАТИСТИКА**\n\n"
        f"{water_bar}\n"
        f"💧 Воды: {water_today}/2000 мл\n\n"
        f"📝 Блюд: {user.get('meals', 0)}",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("◀️ Назад", callback_data="back")
        ]])
    )

async def water_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    keyboard = [
        [InlineKeyboardButton("💧 +200 мл", callback_data="water_add_200")],
        [InlineKeyboardButton("💧 +500 мл", callback_data="water_add_500")],
        [InlineKeyboardButton("💧 +1000 мл", callback_data="water_add_1000")],
        [InlineKeyboardButton("🔄 Сбросить", callback_data="water_reset")],
        [InlineKeyboardButton("◀️ Назад", callback_data="back")]
    ]
    user_id = str(query.from_user.id)
    water_today = user_db.get(user_id, {}).get("water", 0)
    bar = get_progress_bar(water_today, 2000)
    
    await query.edit_message_text(
        f"💧 **ТРЕКЕР ВОДЫ**\n\n{bar}\n💦 {water_today}/2000 мл",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def water_add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    amount = int(query.data.split("_")[2])
    user_id = str(query.from_user.id)
    
    if user_id not in user_db:
        user_db[user_id] = {"history": [], "total_calories": 0, "meals": 0, "water": 0}
    
    user_db[user_id]["water"] = user_db[user_id].get("water", 0) + amount
    save_data(user_db)
    await water_menu(update, context)

async def water_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = str(query.from_user.id)
    if user_id in user_db:
        user_db[user_id]["water"] = 0
        save_data(user_db)
    await water_menu(update, context)

async def help_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.edit_message_text(
        "📚 **ПОМОЩЬ**\n\n"
        "📸 Отправь фото еды\n"
        "/stats - статистика\n"
        "/water 500 - добавить воду\n"
        "/add - добавить продукт",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("◀️ Назад", callback_data="back")
        ]])
    )

async def back_to_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.edit_message_text(
        "📋 **ГЛАВНОЕ МЕНЮ**",
        reply_markup=get_main_menu()
    )

# ========== ЗАПУСК ==========
def main():
    application = Application.builder().token(TELEGRAM_TOKEN).build()
    
    # Команды
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("water", water_command))
    application.add_handler(CommandHandler("add", add_food_command))
    
    # Обработчики
    application.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    application.add_handler(CallbackQueryHandler(photo_action, pattern="photo_action"))
    application.add_handler(CallbackQueryHandler(plan_menu, pattern="plan"))
    application.add_handler(CallbackQueryHandler(stats_menu, pattern="stats"))
    application.add_handler(CallbackQueryHandler(water_menu, pattern="water"))
    application.add_handler(CallbackQueryHandler(help_menu, pattern="help"))
    application.add_handler(CallbackQueryHandler(water_add, pattern="water_add_"))
    application.add_handler(CallbackQueryHandler(water_reset, pattern="water_reset"))
    application.add_handler(CallbackQueryHandler(back_to_menu, pattern="back"))
    
    print("🚀 Бот запущен и работает 24/7!")
    application.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()