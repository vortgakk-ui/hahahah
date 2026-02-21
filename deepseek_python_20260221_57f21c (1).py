import telebot
from telebot import types
import random
import re
import json
import os
import time
import threading
import sys
import logging
from datetime import datetime

# ====================== НАСТРОЙКА ======================
TOKEN = os.environ.get('BOT_TOKEN', '7588173599:AAGl2dhJ-Ui4VsPP2JPg_oHAllP-uRcTQrg')
OWNER_USERNAME = '@kyniks'
ADMIN_PASSWORD = '19472648248243'

if not TOKEN:
    print("❌ ОШИБКА: Токен не задан! Укажите BOT_TOKEN в переменных окружения.")
    sys.exit(1)

# ====================== ЛОГИРОВАНИЕ ======================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.FileHandler('bot.log'), logging.StreamHandler()]
)
logger = logging.getLogger(__name__)

# ====================== ИНИЦИАЛИЗАЦИЯ ======================
try:
    bot = telebot.TeleBot(TOKEN)
    logger.info("✅ Бот инициализирован")
except Exception as e:
    logger.error(f"❌ Ошибка инициализации: {e}")
    sys.exit(1)

DATA_FILE = 'users.json'
PROMO_FILE = 'promocodes.json'
MULTIPLIERS = {2: 45, 3: 25, 5: 20, 100: 10}

users = {}
promocodes = {}
admin_users = set()
games = {}

# Блокировки для потокобезопасности
game_lock = threading.Lock()
users_lock = threading.Lock()
file_lock = threading.Lock()

bot_info = None

# ====================== РАБОТА С ФАЙЛАМИ ======================
def ensure_files():
    for file in [DATA_FILE, PROMO_FILE]:
        if not os.path.exists(file):
            with open(file, 'w', encoding='utf-8') as f:
                json.dump({} if file == DATA_FILE else {}, f)
            logger.info(f"📁 Создан файл {file}")

def load_data():
    global users, promocodes
    ensure_files()
    try:
        with open(DATA_FILE, 'r', encoding='utf-8') as f:
            users = json.load(f)
            users = {str(k): v for k, v in users.items()}
            for uid in users:
                defaults = {'balance': 10000, 'bank': 0, 'total_earned': 0, 'username': '', 'used_promos': []}
                for key, val in defaults.items():
                    if key not in users[uid]:
                        users[uid][key] = val
        logger.info(f"✅ Загружено {len(users)} пользователей")
    except Exception as e:
        logger.error(f"Ошибка загрузки users: {e}")
        users = {}

    try:
        with open(PROMO_FILE, 'r', encoding='utf-8') as f:
            promocodes = json.load(f)
        logger.info(f"✅ Загружено {len(promocodes)} промокодов")
    except Exception as e:
        logger.error(f"Ошибка загрузки promocodes: {e}")
        promocodes = {}

def save_data():
    """Сохраняет данные в файлы (потокобезопасно)"""
    with file_lock:
        try:
            with open(DATA_FILE, 'w', encoding='utf-8') as f:
                json.dump(users, f, ensure_ascii=False, indent=2)
            with open(PROMO_FILE, 'w', encoding='utf-8') as f:
                json.dump(promocodes, f, ensure_ascii=False, indent=2)
            logger.debug("Данные сохранены")
        except Exception as e:
            logger.error(f"Ошибка сохранения: {e}")

load_data()

# ====================== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ======================
def get_user(user_id):
    user_id = str(user_id)
    with users_lock:
        if user_id not in users:
            users[user_id] = {'balance': 10000, 'bank': 0, 'total_earned': 0, 'username': '', 'used_promos': []}
            save_data()
            logger.info(f"👤 Новый пользователь: {user_id}")
        return users[user_id]

def is_admin(user_id):
    return str(user_id) in admin_users

def format_balance(amount):
    try:
        amount = int(amount)
        if amount >= 1_000_000:
            return f"{amount/1_000_000:.2f}кк".replace('.00кк', 'кк').rstrip('0').rstrip('.') + 'кк'
        elif amount >= 1_000:
            return f"{amount/1_000:.2f}к".replace('.00к', 'к').rstrip('0').rstrip('.') + 'к'
        else:
            return str(amount)
    except:
        return str(amount)

def parse_bet(text):
    try:
        text = text.lower().replace(' ', '')
        match = re.match(r'^(\d+(?:\.\d+)?)(кк|к)?$', text)
        if not match:
            return None
        number, suffix = match.groups()
        number = float(number)
        if suffix == 'кк':
            return int(number * 1_000_000)
        elif suffix == 'к':
            return int(number * 1_000)
        else:
            return int(number)
    except:
        return None

def get_user_mention(user_id, username=None):
    if username:
        return f"@{username}"
    return f"<a href='tg://user?id={user_id}'>Пользователь</a>"

def get_game(chat_id):
    chat_id = str(chat_id)
    with game_lock:
        if chat_id not in games:
            games[chat_id] = {
                'active': False, 'timer_running': False, 'start_time': 0, 'end_time': 0,
                'bets': {}, 'total_bets': {2: 0, 3: 0, 5: 0, 100: 0}, 'total_bank': 0,
                'stop_flag': False, 'message_id': None
            }
        return games[chat_id]

# ====================== ИГРОВЫЕ ФУНКЦИИ ======================
def start_game_timer(chat_id):
    chat_id = str(chat_id)
    game = get_game(chat_id)
    with game_lock:
        if game['timer_running']:
            return
        game['timer_running'] = True
        game['active'] = False
        game['stop_flag'] = False
        game['start_time'] = time.time()
        game['end_time'] = time.time() + 60
        game['bets'] = {}
        game['total_bets'] = {2: 0, 3: 0, 5: 0, 100: 0}
        game['total_bank'] = 0

    try:
        msg = bot.send_message(
            int(chat_id),
            "🎲 <b>НОВЫЙ РАУНД!</b>\n\n"
            "⏳ До начала игры: 60 секунд\n"
            "💰 Делайте ставки!\n\n"
            "<b>Как сделать ставку:</b>\n"
            "<code>ставка x2 100</code>\n<code>ставка x3 5к</code>\n<code>ставка x5 1кк</code>\n<code>ставка x100 500</code>\n\n"
            "📊 <b>Шансы:</b> x2(45%) | x3(25%) | x5(20%) | x100(10%)",
            parse_mode='HTML'
        )
        with game_lock:
            game['message_id'] = msg.message_id
    except Exception as e:
        logger.error(f"Не удалось отправить сообщение в чат {chat_id}: {e}")

    timer_thread = threading.Thread(target=game_countdown, args=(chat_id,))
    timer_thread.daemon = True
    timer_thread.start()
    with game_lock:
        game['timer_thread'] = timer_thread

def game_countdown(chat_id):
    try:
        chat_id = str(chat_id)
        for i in range(60, 0, -1):
            time.sleep(1)
            if i % 10 == 0 or i <= 5:
                with game_lock:
                    game = games.get(chat_id)
                    if not game or game.get('stop_flag'):
                        return
                    if game['message_id']:
                        try:
                            bot.edit_message_text(
                                f"🎲 <b>РАУНД ИДЕТ!</b>\n\n"
                                f"⏳ До начала игры: {i} секунд\n"
                                f"💰 Банк: {format_balance(game['total_bank'])}\n"
                                f"👥 Игроков: {len(game['bets'])}\n\n"
                                f"<b>Ставки:</b>\n"
                                f"• x2: {format_balance(game['total_bets'][2])}\n"
                                f"• x3: {format_balance(game['total_bets'][3])}\n"
                                f"• x5: {format_balance(game['total_bets'][5])}\n"
                                f"• x100: {format_balance(game['total_bets'][100])}",
                                int(chat_id),
                                game['message_id'],
                                parse_mode='HTML'
                            )
                        except:
                            pass
            with game_lock:
                game = games.get(chat_id)
                if not game or game.get('stop_flag'):
                    return

        # Проверяем наличие ставок после окончания отсчёта
        with game_lock:
            game = games.get(chat_id)
            if not game or not game['timer_running'] or game.get('stop_flag'):
                return
            if game['total_bank'] == 0:
                game['timer_running'] = False
                # Отправляем сообщение и запускаем новый раунд без удержания блокировки
                need_restart = True
            else:
                game['active'] = True
                need_restart = False

        if need_restart:
            try:
                bot.send_message(int(chat_id), "😴 Нет ставок. Запускаю новый раунд...")
            except:
                pass
            start_game_timer(chat_id)
            return

        # Запускаем игровой процесс (уже без блокировки)
        run_game(chat_id)
    except Exception as e:
        logger.error(f"Ошибка в game_countdown: {e}")
        with game_lock:
            if chat_id in games:
                games[chat_id]['timer_running'] = False
        start_game_timer(chat_id)

def run_game(chat_id):
    try:
        chat_id = str(chat_id)
        with game_lock:
            game = games.get(chat_id)
            if not game:
                return
            bets_copy = game['bets'].copy()
            total_bank_copy = game['total_bank']

        roll = random.randint(1, 100)
        cumulative = 0
        dropped_mult = 2
        for mult, chance in MULTIPLIERS.items():
            cumulative += chance
            if roll <= cumulative:
                dropped_mult = mult
                break

        winners_text = ""
        total_winners = 0
        total_winnings = 0

        # Начисление выигрышей (требует блокировки users)
        with users_lock:
            for user_id, user_bets in bets_copy.items():
                if dropped_mult in user_bets:
                    bet_amount = user_bets[dropped_mult]
                    win_amount = bet_amount * dropped_mult
                    if user_id in users:
                        users[user_id]['balance'] += win_amount
                        users[user_id]['total_earned'] += win_amount - bet_amount
                        total_winners += 1
                        total_winnings += win_amount
                        mention = get_user_mention(user_id, users[user_id].get('username'))
                        winners_text += f"👤 {mention} — {format_balance(bet_amount)} → {format_balance(win_amount)} (x{dropped_mult})\n"

        save_data()  # сохраняем после изменений

        with game_lock:
            if chat_id in games:
                games[chat_id]['active'] = False
                games[chat_id]['timer_running'] = False

        if total_winners > 0:
            result_text = (
                f"🎲 <b>ИГРА ЗАВЕРШЕНА!</b>\n\n"
                f"📊 Выпал множитель: <b>x{dropped_mult}</b>\n"
                f"💰 Общий банк: {format_balance(total_bank_copy)}\n"
                f"💵 Выплачено: {format_balance(total_winnings)}\n"
                f"👥 Победителей: {total_winners}\n\n"
                f"{winners_text}"
            )
        else:
            result_text = (
                f"😞 <b>ИГРА ЗАВЕРШЕНА!</b>\n\n"
                f"📊 Выпал множитель: <b>x{dropped_mult}</b>\n"
                f"💰 Общий банк: {format_balance(total_bank_copy)}\n"
                f"❌ Нет победителей. Все ставки сгорели."
            )

        try:
            bot.send_message(int(chat_id), result_text, parse_mode='HTML')
        except Exception as e:
            logger.error(f"Ошибка отправки результата: {e}")

        time.sleep(3)
        start_game_timer(chat_id)
    except Exception as e:
        logger.error(f"Ошибка в run_game: {e}")
        with game_lock:
            if chat_id in games:
                games[chat_id]['timer_running'] = False
        start_game_timer(chat_id)

# ====================== ОБРАБОТЧИКИ СООБЩЕНИЙ ======================
@bot.message_handler(func=lambda message: message.text and message.text.lower().startswith(('ставка', 'bet')))
def handle_bet(message):
    if message.chat.type == 'private':
        bot.reply_to(message, "❌ Ставки только в группах!")
        return
    user_id = str(message.from_user.id)
    chat_id = str(message.chat.id)
    game = get_game(chat_id)
    with game_lock:
        if game['active']:
            bot.reply_to(message, "❌ Игра уже идёт!")
            return
        if not game['timer_running']:
            bot.reply_to(message, "⏳ Игра не запущена. Напишите /start_game")
            return
    text = message.text.lower()
    match = re.search(r'x(\d+)\s+([\d\.]+(?:кк|к)?)', text)
    if not match:
        bot.reply_to(message, "❌ Формат: ставка x2 100", parse_mode='HTML')
        return
    mult = int(match.group(1))
    amount_str = match.group(2)
    if mult not in MULTIPLIERS:
        bot.reply_to(message, f"❌ Доступны: x2, x3, x5, x100")
        return
    amount = parse_bet(amount_str)
    if amount is None or amount <= 0:
        bot.reply_to(message, "❌ Сумма? Примеры: 100, 2к, 5кк")
        return
    if amount < 10:
        bot.reply_to(message, "❌ Минимум 10")
        return
    user = get_user(user_id)
    if message.from_user.username:
        with users_lock:
            user['username'] = message.from_user.username
    with game_lock:
        if game['active']:
            bot.reply_to(message, "❌ Игра уже идёт!")
            return
        user_bets = game['bets'].get(user_id, {})
        total_bet = sum(user_bets.values()) + amount
        # Проверка баланса (нужна блокировка users)
        with users_lock:
            if total_bet > user['balance']:
                bot.reply_to(message, f"❌ Недостаточно. Баланс: {format_balance(user['balance'])}")
                return
            user['balance'] -= amount
        if user_id not in game['bets']:
            game['bets'][user_id] = {}
        game['bets'][user_id][mult] = game['bets'][user_id].get(mult, 0) + amount
        game['total_bets'][mult] += amount
        game['total_bank'] += amount

    save_data()
    mention = get_user_mention(user_id, message.from_user.username)
    bot.reply_to(message, f"✅ {mention}, ставка x{mult} на {format_balance(amount)} принята!\n💰 Остаток: {format_balance(user['balance'])}", parse_mode='HTML')
    with game_lock:
        if game['message_id']:
            try:
                seconds_left = int(game['end_time'] - time.time())
                bot.edit_message_text(
                    f"🎲 <b>РАУНД ИДЕТ!</b>\n\n"
                    f"⏳ До начала: {seconds_left} сек\n"
                    f"💰 Банк: {format_balance(game['total_bank'])}\n"
                    f"👥 Игроков: {len(game['bets'])}\n\n"
                    f"<b>Ставки:</b>\n"
                    f"• x2: {format_balance(game['total_bets'][2])}\n"
                    f"• x3: {format_balance(game['total_bets'][3])}\n"
                    f"• x5: {format_balance(game['total_bets'][5])}\n"
                    f"• x100: {format_balance(game['total_bets'][100])}",
                    int(chat_id),
                    game['message_id'],
                    parse_mode='HTML'
                )
            except:
                pass

@bot.message_handler(commands=['start_game'])
def start_game_in_chat(message):
    if message.chat.type == 'private':
        bot.reply_to(message, "❌ Команда только в группах")
        return
    chat_id = str(message.chat.id)
    user_id = str(message.from_user.id)
    try:
        chat_member = bot.get_chat_member(int(chat_id), int(user_id))
        if chat_member.status not in ['administrator', 'creator']:
            bot.reply_to(message, "❌ Только админы чата")
            return
    except:
        bot.reply_to(message, "❌ Ошибка проверки прав. Бот админ?")
        return
    game = get_game(chat_id)
    with game_lock:
        if game['timer_running']:
            bot.reply_to(message, "⏳ Игра уже запущена")
            return
    start_game_timer(chat_id)
    bot.reply_to(message, "🎲 Игра запущена!")

@bot.message_handler(commands=['stop_game'])
def stop_game(message):
    if message.chat.type == 'private':
        bot.reply_to(message, "❌ Команда только в группах")
        return
    user_id = str(message.from_user.id)
    chat_id = str(message.chat.id)
    try:
        chat_member = bot.get_chat_member(int(chat_id), int(user_id))
        is_chat_admin = chat_member.status in ['administrator', 'creator']
        if not (is_chat_admin or is_admin(user_id)):
            bot.reply_to(message, "❌ Только админы")
            return
    except:
        if not is_admin(user_id):
            bot.reply_to(message, "❌ Только админы")
            return
    game = get_game(chat_id)
    with game_lock:
        if not game['timer_running'] and not game['active']:
            bot.reply_to(message, "⏳ Нет активной игры")
            return
        game['stop_flag'] = True
        # Возврат ставок (нужна блокировка users)
        with users_lock:
            for uid, bets in game['bets'].items():
                if uid in users:
                    users[uid]['balance'] += sum(bets.values())
        game['timer_running'] = False
        game['active'] = False
        game['bets'] = {}
        game['total_bets'] = {2: 0, 3: 0, 5: 0, 100: 0}
        game['total_bank'] = 0
    save_data()
    bot.reply_to(message, "🛑 Игра остановлена. Ставки возвращены.")

@bot.message_handler(commands=['time'])
def time_command(message):
    chat_id = str(message.chat.id)
    game = get_game(chat_id)
    with game_lock:
        if game['active']:
            bot.reply_to(message, "🎲 Игра идёт, ожидайте...")
            return
        if not game['timer_running']:
            bot.reply_to(message, "⏳ Нет активной игры. /start_game")
            return
        seconds_left = max(0, int(game['end_time'] - time.time()))
        total_bank = game['total_bank']
        total_bets = game['total_bets']
        players = len(game['bets'])
    bot.reply_to(message,
        f"⏳ <b>До начала:</b> {seconds_left} сек\n"
        f"💰 <b>Банк:</b> {format_balance(total_bank)}\n"
        f"👥 <b>Игроков:</b> {players}\n"
        f"📊 <b>Ставки:</b>\n"
        f"• x2: {format_balance(total_bets[2])}\n"
        f"• x3: {format_balance(total_bets[3])}\n"
        f"• x5: {format_balance(total_bets[5])}\n"
        f"• x100: {format_balance(total_bets[100])}",
        parse_mode='HTML')

@bot.message_handler(commands=['balance'])
def balance_command(message):
    user = get_user(str(message.from_user.id))
    mention = get_user_mention(message.from_user.id, message.from_user.username)
    bot.reply_to(message,
        f"{mention}\n"
        f"💰 Баланс: {format_balance(user['balance'])}\n"
        f"🏦 В банке: {format_balance(user['bank'])}",
        parse_mode='HTML')

@bot.message_handler(commands=['top'])
def top_command(message):
    with users_lock:
        sorted_users = sorted(
            [(uid, data) for uid, data in users.items() if data.get('total_earned', 0) > 0],
            key=lambda x: x[1].get('total_earned', 0),
            reverse=True
        )[:10]
    if not sorted_users:
        bot.reply_to(message, "🏆 Топ пока пуст.")
        return
    text = "🏆 <b>ТОП ПО ЗАРАБОТКУ</b>\n\n"
    for i, (uid, data) in enumerate(sorted_users, 1):
        mention = get_user_mention(uid, data.get('username'))
        earned = data.get('total_earned', 0)
        balance = data.get('balance', 0) + data.get('bank', 0)
        medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else "🔹"
        text += f"{medal} {i}. {mention} — заработал: {format_balance(earned)} (всего: {format_balance(balance)})\n"
    bot.reply_to(message, text, parse_mode='HTML')

@bot.message_handler(commands=['help'])
def help_command(message):
    help_text = (
        "🎲 <b>Игра на множители</b>\n\n"
        "<b>Как играть:</b>\n"
        "1. Админ запускает игру командой /start_game\n"
        "2. Игроки делают ставки: <code>ставка x2 100</code>\n"
        "3. Игра запускается через 60 секунд\n\n"
        "<b>Команды:</b>\n"
        "/start_game - запустить (админ)\n"
        "/stop_game - остановить (админ)\n"
        "/time - время до игры\n"
        "/balance - баланс\n"
        "/top - топ игроков\n"
        "/promo КОД - активировать промокод\n"
        "/bank - управление банком\n"
        "/help - помощь\n\n"
        "📊 <b>Шансы:</b> x2(45%) x3(25%) x5(20%) x100(10%)"
    )
    bot.reply_to(message, help_text, parse_mode='HTML')

# Админ-команды
@bot.message_handler(commands=['admin'])
def admin_login(message):
    if message.chat.type != 'private':
        bot.reply_to(message, "❌ /admin только в ЛС")
        return
    args = message.text.split()
    if len(args) != 2:
        bot.send_message(message.chat.id, "❌ Использование: /admin пароль")
        return
    if args[1] == ADMIN_PASSWORD:
        admin_users.add(str(message.from_user.id))
        bot.send_message(message.chat.id,
            "🔑✅ Вы вошли в админ-панель!\n\n"
            "📋 <b>Админ-панель:</b>\n"
            "• <code>/add @username сумма</code>\n"
            "• <code>/addpromo код сумма</code>\n"
            "• <code>/delpromo код</code>\n"
            "• <code>/promos</code>\n"
            "• <code>/stats</code>\n"
            "• <code>/admin_exit</code>",
            parse_mode='HTML')
        logger.info(f"🔑 Админ вошёл: {message.from_user.id}")
    else:
        bot.send_message(message.chat.id, "🔑❌ Неверный пароль")

@bot.message_handler(commands=['admin_exit'])
def admin_exit(message):
    user_id = str(message.from_user.id)
    if user_id in admin_users:
        admin_users.remove(user_id)
        bot.send_message(message.chat.id, "👋 Вы вышли из админки")
        logger.info(f"👋 Админ вышел: {user_id}")
    else:
        bot.send_message(message.chat.id, "❌ Вы не в админке")

@bot.message_handler(commands=['add'])
def add_balance(message):
    if message.chat.type != 'private':
        bot.reply_to(message, "❌ /add только в ЛС")
        return
    user_id = str(message.from_user.id)
    if not is_admin(user_id):
        bot.send_message(message.chat.id, "❌ Нет прав")
        return
    try:
        parts = message.text.split()
        if len(parts) != 3:
            bot.send_message(message.chat.id, "❌ Использование: /add @username сумма")
            return
        target_username = parts[1].replace('@', '').lower()
        amount = parse_bet(parts[2])
        if amount is None or amount <= 0:
            bot.send_message(message.chat.id, "❌ Сумма? Примеры: 100, 2к, 5кк")
            return
        target_id = None
        with users_lock:
            for uid, data in users.items():
                if data.get('username', '').lower() == target_username:
                    target_id = uid
                    break
        if not target_id:
            bot.send_message(message.chat.id, "❌ Пользователь не найден")
            return
        with users_lock:
            users[target_id]['balance'] += amount
        save_data()
        bot.send_message(message.chat.id, f"➕✅ Пользователю @{target_username} начислено {format_balance(amount)}")
        logger.info(f"➕ Админ {user_id} начислил {amount} {target_username}")
        try:
            bot.send_message(int(target_id), f"💰 Вам начислено {format_balance(amount)} администратором!")
        except:
            pass
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Ошибка: {e}")

@bot.message_handler(commands=['addpromo'])
def create_promo(message):
    if message.chat.type != 'private':
        bot.reply_to(message, "❌ /addpromo только в ЛС")
        return
    user_id = str(message.from_user.id)
    if not is_admin(user_id):
        bot.send_message(message.chat.id, "❌ Нет прав")
        return
    try:
        parts = message.text.split()
        if len(parts) != 3:
            bot.send_message(message.chat.id, "❌ Использование: /addpromo код сумма")
            return
        code = parts[1].upper()
        amount = parse_bet(parts[2])
        if amount is None or amount <= 0:
            bot.send_message(message.chat.id, "❌ Сумма?")
            return
        promocodes[code] = {'amount': amount, 'created_by': user_id, 'created_at': time.time()}
        save_data()
        bot.send_message(message.chat.id, f"🎟✅ Промокод <code>{code}</code> на {format_balance(amount)} создан", parse_mode='HTML')
        logger.info(f"🎟 Создан промокод {code} на {amount}")
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Ошибка: {e}")

@bot.message_handler(commands=['delpromo'])
def delete_promo(message):
    if message.chat.type != 'private':
        bot.reply_to(message, "❌ /delpromo только в ЛС")
        return
    user_id = str(message.from_user.id)
    if not is_admin(user_id):
        bot.send_message(message.chat.id, "❌ Нет прав")
        return
    try:
        parts = message.text.split()
        if len(parts) != 2:
            bot.send_message(message.chat.id, "❌ Использование: /delpromo код")
            return
        code = parts[1].upper()
        if code in promocodes:
            del promocodes[code]
            save_data()
            bot.send_message(message.chat.id, f"✅ Промокод <code>{code}</code> удалён", parse_mode='HTML')
            logger.info(f"🗑 Удалён промокод {code}")
        else:
            bot.send_message(message.chat.id, "❌ Промокод не найден")
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Ошибка: {e}")

@bot.message_handler(commands=['promos'])
def list_promos(message):
    if message.chat.type != 'private':
        bot.reply_to(message, "❌ /promos только в ЛС")
        return
    if not is_admin(str(message.from_user.id)):
        bot.send_message(message.chat.id, "❌ Нет прав")
        return
    if not promocodes:
        bot.send_message(message.chat.id, "📭 Нет активных промокодов")
        return
    text = "🎟 <b>Активные промокоды:</b>\n\n"
    for code, data in promocodes.items():
        text += f"• <code>{code}</code> — {format_balance(data['amount'])}\n"
    bot.send_message(message.chat.id, text, parse_mode='HTML')

@bot.message_handler(commands=['stats'])
def stats(message):
    if message.chat.type != 'private':
        bot.reply_to(message, "❌ /stats только в ЛС")
        return
    if not is_admin(str(message.from_user.id)):
        bot.send_message(message.chat.id, "❌ Нет прав")
        return
    with users_lock:
        total_users = len(users)
        total_balance = sum(u.get('balance', 0) for u in users.values())
        total_bank = sum(u.get('bank', 0) for u in users.values())
    total_promos = len(promocodes)
    active_games = sum(1 for g in games.values() if g.get('timer_running', False))
    stats_text = (
        f"📊 <b>Статистика бота</b>\n\n"
        f"👥 Пользователей: {total_users}\n"
        f"💰 Общий баланс: {format_balance(total_balance)}\n"
        f"🏦 Общий банк: {format_balance(total_bank)}\n"
        f"🎮 Активных игр: {active_games}\n"
        f"🎟 Промокодов: {total_promos}"
    )
    bot.send_message(message.chat.id, stats_text, parse_mode='HTML')

@bot.message_handler(commands=['promo'])
def use_promo(message):
    user_id = str(message.from_user.id)
    user = get_user(user_id)
    parts = message.text.split()
    if len(parts) != 2:
        bot.send_message(message.chat.id, "❌ Использование: /promo КОД")
        return
    code = parts[1].upper()
    if code not in promocodes:
        bot.send_message(message.chat.id, "❌ Промокод не найден")
        return
    if code in user['used_promos']:
        bot.send_message(message.chat.id, "❌ Вы уже активировали этот промокод")
        return
    promo = promocodes[code]
    with users_lock:
        user['balance'] += promo['amount']
        user['used_promos'].append(code)
        user['total_earned'] += promo['amount']
    del promocodes[code]
    save_data()
    bot.send_message(message.chat.id, f"🎁✅ Промокод активирован! +{format_balance(promo['amount'])}\n💰 Новый баланс: {format_balance(user['balance'])}")
    logger.info(f"🎁 Активирован промокод {code} пользователем {user_id}")

@bot.message_handler(commands=['bank'])
def bank_command(message):
    user_id = str(message.from_user.id)
    user = get_user(user_id)
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("📥 Положить", callback_data="bank_deposit"),
        types.InlineKeyboardButton("📤 Снять", callback_data="bank_withdraw")
    )
    bot.send_message(message.chat.id,
        f"🏦 <b>Банк</b>\n\n"
        f"💰 На руках: {format_balance(user['balance'])}\n"
        f"🏦 В банке: {format_balance(user['bank'])}",
        reply_markup=markup,
        parse_mode='HTML')

@bot.callback_query_handler(func=lambda call: call.data.startswith('bank_'))
def bank_callback(call):
    action = call.data.split('_')[1]
    if action == 'deposit':
        msg = bot.send_message(call.message.chat.id, "💰 Введите сумму для пополнения:")
        bot.register_next_step_handler(msg, process_bank_deposit, call.from_user.id)
    elif action == 'withdraw':
        msg = bot.send_message(call.message.chat.id, "💰 Введите сумму для снятия:")
        bot.register_next_step_handler(msg, process_bank_withdraw, call.from_user.id)
    bot.answer_callback_query(call.id)

def process_bank_deposit(message, user_id):
    user = get_user(user_id)
    amount = parse_bet(message.text)
    if amount is None or amount <= 0:
        bot.send_message(message.chat.id, "❌ Некорректная сумма")
        return
    if amount < 10:
        bot.send_message(message.chat.id, "❌ Минимум 10")
        return
    with users_lock:
        if amount > user['balance']:
            bot.send_message(message.chat.id, f"❌ Недостаточно. Баланс: {format_balance(user['balance'])}")
            return
        user['balance'] -= amount
        user['bank'] += amount
    save_data()
    bot.send_message(message.chat.id, f"✅ Вы положили {format_balance(amount)} в банк\n💰 Баланс: {format_balance(user['balance'])}\n🏦 В банке: {format_balance(user['bank'])}")

def process_bank_withdraw(message, user_id):
    user = get_user(user_id)
    amount = parse_bet(message.text)
    if amount is None or amount <= 0:
        bot.send_message(message.chat.id, "❌ Некорректная сумма")
        return
    if amount < 10:
        bot.send_message(message.chat.id, "❌ Минимум 10")
        return
    with users_lock:
        if amount > user['bank']:
            bot.send_message(message.chat.id, f"❌ Недостаточно в банке. В банке: {format_balance(user['bank'])}")
            return
        user['bank'] -= amount
        user['balance'] += amount
    save_data()
    bot.send_message(message.chat.id, f"✅ Вы сняли {format_balance(amount)} из банка\n💰 Баланс: {format_balance(user['balance'])}\n🏦 В банке: {format_balance(user['bank'])}")

@bot.message_handler(commands=['start'])
def start_private(message):
    if message.chat.type != 'private':
        return
    user_id = str(message.from_user.id)
    user = get_user(user_id)
    if message.from_user.username:
        with users_lock:
            user['username'] = message.from_user.username
            save_data()
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    markup.add('💰 Баланс', '🏦 Банк', '🏆 Топ', '🎮 Игра в чате')
    bot.send_message(message.chat.id,
        f"👑 Владелец: {OWNER_USERNAME}\n\n"
        f"🎲 <b>Игра на множители</b>\n\n"
        f"💰 Твой баланс: {format_balance(user['balance'])}\n"
        f"🏦 В банке: {format_balance(user['bank'])}\n\n"
        f"<b>Как играть:</b>\n"
        f"1. Добавь бота в группу\n"
        f"2. Дай права админа\n"
        f"3. Админ пишет /start_game\n"
        f"4. Игроки пишут: <code>ставка x2 100</code>\n\n"
        f"📊 <b>Шансы:</b> x2(45%) x3(25%) x5(20%) x100(10%)",
        reply_markup=markup,
        parse_mode='HTML')
    logger.info(f"👤 Пользователь {user_id} запустил бота")

@bot.message_handler(func=lambda message: message.text == '💰 Баланс')
def balance_text(message):
    balance_command(message)

@bot.message_handler(func=lambda message: message.text == '🏦 Банк')
def bank_text(message):
    bank_command(message)

@bot.message_handler(func=lambda message: message.text == '🏆 Топ')
def top_text(message):
    top_command(message)

@bot.message_handler(func=lambda message: message.text == '🎮 Игра в чате')
def game_info(message):
    bot.send_message(message.chat.id,
        "🎮 <b>Как играть в чатах:</b>\n\n"
        "1. Добавьте бота в группу\n"
        "2. Дайте права администратора\n"
        "3. Админ пишет /start_game\n"
        "4. Игроки пишут: <code>ставка x2 100</code>\n\n"
        "Команды в чате: /time, /balance, /top",
        parse_mode='HTML')

# ====================== ЗАПУСК ======================
if __name__ == '__main__':
    print("=" * 60)
    print("🚀 ЗАПУСК БОТА")
    print("=" * 60)
    print(f"👑 Владелец: {OWNER_USERNAME}")
    print(f"🔑 Пароль админа: {ADMIN_PASSWORD}")
    print(f"👥 Загружено пользователей: {len(users)}")
    print(f"🎟 Загружено промокодов: {len(promocodes)}")
    print("=" * 60)

    try:
        bot_info = bot.get_me()
        print(f"✅ Бот @{bot_info.username} подключён!")
    except Exception as e:
        print(f"❌ Ошибка подключения: {e}")
        print("Проверьте токен и интернет.")
        sys.exit(1)

    print("🟢 Бот запущен и готов к работе!")
    print("=" * 60)

    while True:
        try:
            bot.infinity_polling(timeout=60, long_polling_timeout=60)
        except KeyboardInterrupt:
            print("\n👋 Бот остановлен")
            break
        except Exception as e:
            logger.error(f"❌ Ошибка polling: {e}")
            print("🔄 Перезапуск через 5 секунд...")
            time.sleep(5)