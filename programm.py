import csv
import json
import math
import os
import platform
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk
import cv2
import mediapipe as mp
import pyautogui
from PIL import Image, ImageDraw, ImageFilter, ImageTk

try:
    import win32con
    import win32gui
    HAS_WIN32 = True
except ImportError:
    HAS_WIN32 = False

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.01


def hex_to_rgba(hex_color, alpha=255):
    hex_color = hex_color.lstrip("#")
    return (
        int(hex_color[0:2], 16),
        int(hex_color[2:4], 16),
        int(hex_color[4:6], 16),
        alpha,
    )


# ------------------ ВСПОМОГАТЕЛЬНЫЕ ПОДПРОГРАММЫ ------------------
DEFAULT_CONFIG = {
    "app": {
        "title": "Gesture Scenarios",
        "geometry": "1060x660",
        "min_size": [900, 580],
        "theme_mode": "light",
        "default_scenario": "sign_words_db",
        "active_profile": "default",
    },
    "camera": {
        "index": 0,
        "backend": "CAP_DSHOW",
        "flip_horizontal": True,
        "max_num_hands": 1,
        "min_detection_confidence": 0.6,
        "min_tracking_confidence": 0.6,
    },
    "scenarios": {
        "sign_words_db": {"db_path": "help.json"},
        "mouse": {
            "smoothing": 0.22,
            "margin": 0.14,
            "click_threshold": 0.055,
            "click_cooldown": 0.45,
        },
        "powerpoint": {
            "history_len": 10,
            "swipe_threshold": 0.20,
            "cooldown": 1.0,
            "max_hold_time": 3.0,
            "smoothing": 0.24,
            "margin": 0.14,
            "click_threshold": 0.055,
            "click_cooldown": 0.45,
            "palm_exit_hold": 0.25,
            "pyautogui_pause": 0.02,
        },
        "media": {"cooldown": 0.8},
        "reader": {
            "history_len": 10,
            "swipe_threshold": 0.20,
            "cooldown": 0.9,
            "zoom_cooldown": 0.5,
            "pinch_max_dist": 0.095,
            "zoom_delta_threshold": 0.022,
            "zoom_scroll_step": 240,
            "find_cooldown": 1.2,
        },
    },
    "hotkeys": {"stop_key": 27},
}

PROFILES = {
    "default": {
        "camera": {"min_detection_confidence": 0.6, "min_tracking_confidence": 0.6},
        "mouse": {"smoothing": 0.22},
        "powerpoint": {"cooldown": 1.0, "swipe_threshold": 0.20},
        "reader": {"cooldown": 0.9, "swipe_threshold": 0.20},
    },
    "low_light": {
        "camera": {"min_detection_confidence": 0.5, "min_tracking_confidence": 0.5},
        "mouse": {"smoothing": 0.30},
        "powerpoint": {"cooldown": 1.25, "swipe_threshold": 0.22},
        "reader": {"cooldown": 1.1, "swipe_threshold": 0.22},
    },
    "presentation": {
        "camera": {"min_detection_confidence": 0.68, "min_tracking_confidence": 0.65},
        "mouse": {"smoothing": 0.18},
        "powerpoint": {"cooldown": 1.4, "swipe_threshold": 0.25},
        "reader": {"cooldown": 1.2, "swipe_threshold": 0.24},
    },
}


class SessionLogger:
    """Потокобезопасный логгер с записью в файл и кольцевым буфером для UI."""

    def __init__(self, base_dir, max_lines=300):
        self.log_dir = os.path.join(base_dir, "logs")
        os.makedirs(self.log_dir, exist_ok=True)
        self.log_path = os.path.join(self.log_dir, "app.log")
        self.buffer = deque(maxlen=max_lines)
        self._lock = threading.Lock()

    def log(self, level, message):
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] [{level}] {message}"
        with self._lock:
            self.buffer.append(line)
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception:
                pass

    def get_text(self):
        with self._lock:
            return "\n".join(self.buffer)


class ConfigManager:
    """Загрузка, слияние с дефолтами и атомарное сохранение config.json."""

    def __init__(self, base_dir, logger, filename="config.json"):
        self.path = os.path.join(base_dir, filename)
        self.logger = logger
        self.data = self._deep_copy(DEFAULT_CONFIG)

    @staticmethod
    def _deep_copy(obj):
        return json.loads(json.dumps(obj))

    def _merge(self, base, override):
        result = self._deep_copy(base)
        if not isinstance(override, dict):
            return result
        for k, v in override.items():
            if isinstance(v, dict) and isinstance(result.get(k), dict):
                result[k] = self._merge(result[k], v)
            else:
                result[k] = v
        return result

    def load(self):
        if not os.path.exists(self.path):
            self.save(self.data)
            self.logger.log("INFO", f"Создан базовый конфиг: {self.path}")
            return self.data
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            self.data = self._merge(DEFAULT_CONFIG, loaded)
            self.logger.log("INFO", f"Конфиг загружен: {self.path}")
        except Exception as e:
            self.logger.log("ERROR", f"Ошибка чтения config.json, откат к дефолту: {e}")
            self.data = self._deep_copy(DEFAULT_CONFIG)
        return self.data

    def save(self, data=None):
        payload = self.data if data is None else data
        tmp_path = self.path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, self.path)
        self.data = payload
        self.logger.log("INFO", f"Конфиг сохранён: {self.path}")


class ProfileManager:
    """Применение готовых профилей чувствительности к конфигурации."""

    def __init__(self, config_manager, logger):
        self.config_manager = config_manager
        self.logger = logger

    def list_profiles(self):
        return list(PROFILES.keys())

    def apply_profile(self, name):
        if name not in PROFILES:
            return False
        patch = PROFILES[name]
        cfg = self.config_manager.data
        for section, values in patch.items():
            if section == "camera":
                cfg.setdefault("camera", {}).update(values)
            else:
                cfg.setdefault("scenarios", {}).setdefault(section, {}).update(values)
        cfg.setdefault("app", {})["active_profile"] = name
        self.config_manager.save(cfg)
        self.logger.log("INFO", f"Активирован профиль: {name}")
        return True


class TelemetryExporter:
    """Учёт сессий и экспорт истории в JSON/CSV."""

    def __init__(self, base_dir, logger):
        self.export_dir = os.path.join(base_dir, "exports")
        os.makedirs(self.export_dir, exist_ok=True)
        self.json_path = os.path.join(self.export_dir, "sessions.json")
        self.csv_path = os.path.join(self.export_dir, "sessions.csv")
        self.logger = logger
        self.records = self._load_existing()

    def _load_existing(self):
        if not os.path.exists(self.json_path):
            return []
        try:
            with open(self.json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            return []

    def record_session(self, scenario_id, scenario_title, duration_sec, status="completed"):
        entry = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "scenario_id": scenario_id,
            "scenario_title": scenario_title,
            "duration_sec": round(float(duration_sec), 2),
            "status": status,
        }
        self.records.append(entry)
        try:
            with open(self.json_path, "w", encoding="utf-8") as f:
                json.dump(self.records, f, ensure_ascii=False, indent=2)
            with open(self.csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(
                    f, fieldnames=["timestamp", "scenario_id", "scenario_title", "duration_sec", "status"]
                )
                writer.writeheader()
                writer.writerows(self.records)
            self.logger.log("INFO", f"Сессия экспортирована: {scenario_title} ({duration_sec:.1f}s)")
        except Exception as e:
            self.logger.log("ERROR", f"Ошибка экспорта телеметрии: {e}")


class SystemDiagnostics:
    """Проверка камеры, файлов проекта, экрана и Win32 API."""

    def __init__(self, base_dir):
        self.base_dir = base_dir

    def run_check(self, cam_index=0, backend_name="CAP_DSHOW"):
        sw, sh = pyautogui.size()
        help_exists = os.path.exists(os.path.join(self.base_dir, "help.json"))
        cfg_exists = os.path.exists(os.path.join(self.base_dir, "config.json"))

        backend = cv2.CAP_DSHOW if backend_name == "CAP_DSHOW" else 0
        cap = cv2.VideoCapture(cam_index, backend)
        cam_ok = cap.isOpened()
        frame_ok = False
        resolution = "N/A"
        if cam_ok:
            ok, frame = cap.read()
            frame_ok = bool(ok and frame is not None)
            if frame_ok:
                h, w = frame.shape[:2]
                resolution = f"{w}x{h}"
        cap.release()

        lines = [
            f"OS: {platform.system()} {platform.release()} ({platform.python_version()})",
            f"Screen: {sw}x{sh}",
            f"Win32 API: {'OK' if HAS_WIN32 else 'NOT INSTALLED'}",
            f"config.json: {'OK' if cfg_exists else 'MISSING'}",
            f"help.json: {'OK' if help_exists else 'MISSING'}",
            f"Camera[{cam_index}] open: {'OK' if cam_ok else 'FAIL'} | frame: {'OK' if frame_ok else 'FAIL'} ({resolution})",
        ]
        return "\n".join(lines)


# ------------------ ЛОГИКА СЦЕНАРИЕВ ------------------
class BaseScenario:
    id = "base"
    title = "Сценарий"
    subtitle = "GESTURES • MODE"
    hint = "Описание жестов"

    def reset(self):
        pass

    def process_frame(self, img, lm, mp_hands, mp_draw):
        return img


class SignWordsDatabaseScenario(BaseScenario):
    id = "sign_words_db"
    title = "Переводчик жестов (35+ слов)"
    subtitle = "JSON DB • COMBO GESTURES • 30+ WORDS"
    hint = "Собирает длинные фразы из help.json: базовые жесты и связки из 2 жестов"

    TIP_IDS = [4, 8, 12, 16, 20]

    def __init__(self, db_path="help.json", logger=None):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        self.db_path = db_path if os.path.isabs(db_path) else os.path.join(base_dir, db_path)
        self.logger = logger
        self.entries = []
        self.combo_map = {}
        self.hold_time = 0.85
        self.cooldown = 1.0
        self.combo_window = 2.2
        self._load_db()
        self.reset()

    def _load_db(self):
        default_words = {
            "HELLO": {"word": "Здравствуйте", "pattern": "PALM", "desc": "Ладонь"},
            "YES": {"word": "да", "pattern": "THUMB_UP", "desc": "Большой вверх"},
            "NO": {"word": "нет", "pattern": "THUMB_DOWN", "desc": "Большой вниз"},
            "V_SIGN": {"word": "мы", "pattern": "V_SIGN", "desc": "Жест V"},
            "HELP": {"word": "помогите", "pattern": "PINKY_THUMB", "desc": "Большой + мизинец"},
            "UNDO": {"word": "[НАЗАД]", "pattern": "COMBO:FIST_CIRCLE+THUMB_DOWN", "desc": "Стереть слово"},
            "CLEAR": {"word": "[ОЧИСТИТЬ]", "pattern": "COMBO:FIST_CIRCLE+FIST_CIRCLE", "desc": "Очистить"},
        }
        data = {"settings": {}, "words": default_words}
        if os.path.exists(self.db_path):
            try:
                with open(self.db_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:
                if self.logger:
                    self.logger.log("ERROR", f"Ошибка чтения JSON-базы: {e}")

        cfg = data.get("settings", {})
        self.hold_time = float(cfg.get("hold_time", 0.85))
        self.cooldown = float(cfg.get("cooldown", 1.0))
        self.combo_window = float(cfg.get("combo_window", 2.2))

        words = data.get("words", {})
        self.entries = []
        self.combo_map = {}

        for key, item in words.items():
            pattern = item.get("pattern", "")
            word = item.get("word", key)
            desc = item.get("desc", pattern)
            if pattern.startswith("COMBO:"):
                pair = tuple(pattern.replace("COMBO:", "").split("+"))
                if len(pair) == 2:
                    self.combo_map[pair] = (word, desc)
            else:
                self.entries.append((pattern, key, word, desc))

    def reset(self):
        self.sentence = []
        self.prev_base_key = None
        self.prev_base_time = 0.0
        self.candidate_key = None
        self.candidate_since = 0.0
        self.last_commit_time = 0.0
        self.status_text = "Ожидание жеста"

    def _base_patterns(self, lm):
        thumb_tip = lm.landmark[4]
        thumb_mcp = lm.landmark[2]
        wrist = lm.landmark[0]
        index_tip = lm.landmark[8]

        fingers = [1 if abs(thumb_tip.x - lm.landmark[3].x) > 0.05 else 0]
        for tip in self.TIP_IDS[1:]:
            fingers.append(1 if lm.landmark[tip].y < lm.landmark[tip - 2].y else 0)

        pinch = math.hypot(thumb_tip.x - index_tip.x, thumb_tip.y - index_tip.y) < 0.055
        thumb_up = thumb_tip.y < thumb_mcp.y - 0.04 and sum(fingers[1:]) == 0
        thumb_down = thumb_tip.y > wrist.y + 0.02 and sum(fingers[1:]) == 0

        matched = []
        if sum(fingers) == 5:
            matched.append("PALM")
        if thumb_up:
            matched.append("THUMB_UP")
        if thumb_down:
            matched.append("THUMB_DOWN")
        if sum(fingers) == 0 and not thumb_down:
            matched.append("FIST_CIRCLE")
        if fingers[1:] == [1, 1, 0, 0]:
            matched.append("V_SIGN")
        if fingers[1:] == [1, 1, 1, 0]:
            matched.append("THREE_FINGERS")
        if pinch and sum(fingers[2:]) == 0:
            matched.append("PINCH_OPEN")
        if fingers[0] == 1 and fingers[4] == 1 and sum(fingers[1:4]) == 0:
            matched.append("PINKY_THUMB")
        if fingers[1:] == [1, 0, 0, 0]:
            matched.append("INDEX_FWD")
            matched.append("INDEX_SELF")
        if sum(fingers[1:]) >= 4:
            matched.append("FLAT_CHEST")
            matched.append("WAVE_PALM")
        return matched

    def _commit_word(self, word):
        if word == "[НАЗАД]":
            if self.sentence:
                self.sentence.pop()
        elif word == "[ОЧИСТИТЬ]":
            self.sentence.clear()
        else:
            if not self.sentence or self.sentence[-1] != word:
                self.sentence.append(word)

    def process_frame(self, img, lm, mp_hands, mp_draw):
        h, w, _ = img.shape
        now = time.time()

        if lm is not None:
            mp_draw.draw_landmarks(img, lm, mp_hands.HAND_CONNECTIONS)
            patterns = self._base_patterns(lm)

            chosen = None
            for pat, key, word, desc in self.entries:
                if pat in patterns:
                    chosen = (key, word, desc)
                    break

            if chosen:
                key, word, desc = chosen
                if key != self.candidate_key:
                    self.candidate_key = key
                    self.candidate_since = now

                progress = min(1.0, (now - self.candidate_since) / self.hold_time)
                combo_hint = ""
                if self.prev_base_key and (now - self.prev_base_time) <= self.combo_window:
                    combo_hint = f" [{self.prev_base_key}+?]"
                self.status_text = f"{desc}{combo_hint} {int(progress * 100)}%"

                if progress >= 1.0 and (now - self.last_commit_time) > self.cooldown:
                    if self.prev_base_key and (now - self.prev_base_time) <= self.combo_window:
                        pair = (self.prev_base_key, key)
                        if pair in self.combo_map:
                            combo_word, _ = self.combo_map[pair]
                            self._commit_word(combo_word)
                            self.prev_base_key = None
                            self.last_commit_time = now
                            self.candidate_since = now
                        else:
                            self.prev_base_key = key
                            self.prev_base_time = now
                            self.last_commit_time = now
                            self.candidate_since = now
                    else:
                        self.prev_base_key = key
                        self.prev_base_time = now
                        if not any(p[0] == key for p in self.combo_map):
                            self._commit_word(word)
                        self.last_commit_time = now
                        self.candidate_since = now
            else:
                self.candidate_key = None
                self.status_text = "Жест не опознан"
        else:
            self.candidate_key = None
            self.status_text = "Рука не в кадре"

        full_text = " ".join(self.sentence) if self.sentence else "—"
        line1 = full_text[:72]
        line2 = full_text[72:144]

        cv2.rectangle(img, (15, h - 125), (w - 15, h - 38), (15, 23, 42), -1)
        cv2.putText(img, f"Words: {len(self.sentence)} | {self.status_text}", (25, 38),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.68, (52, 211, 153), 2)
        cv2.putText(img, line1, (25, h - 88), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (255, 255, 255), 2)
        if line2:
            cv2.putText(img, line2, (25, h - 54), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (226, 232, 240), 2)
        cv2.putText(img, f"ESC - stop | DB: {os.path.basename(self.db_path)}", (20, h - 14),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (203, 213, 225), 1)
        return img


class MouseScenario(BaseScenario):
    id = "mouse"
    title = "Мышь пальцем"
    subtitle = "1 FINGER: MOVE • PINCH: L-CLICK • V: R-CLICK"
    hint = "Указательный палец — курсор, щипок — левый клик, V — правый клик, ладонь — пауза"

    TIP_IDS = [4, 8, 12, 16, 20]

    def __init__(self, smoothing=0.22, margin=0.14, click_threshold=0.055, click_cooldown=0.45):
        self.smoothing = smoothing
        self.margin = margin
        self.click_threshold = click_threshold
        self.click_cooldown = click_cooldown
        self.screen_w, self.screen_h = pyautogui.size()
        self.reset()

    def reset(self):
        self.prev_x = None
        self.prev_y = None
        self.last_left_click = 0.0
        self.last_right_click = 0.0
        self.last_action = None

    def fingers_state(self, lm):
        f = [1 if lm.landmark[self.TIP_IDS[0]].x < lm.landmark[self.TIP_IDS[0] - 1].x else 0]
        for tip in self.TIP_IDS[1:]:
            f.append(1 if lm.landmark[tip].y < lm.landmark[tip - 2].y else 0)
        return f

    @staticmethod
    def _clamp01(val, low, high):
        if high <= low:
            return 0.5
        return max(0.0, min(1.0, (val - low) / (high - low)))

    def process_frame(self, img, lm, mp_hands, mp_draw):
        h, w, _ = img.shape
        x1, y1 = int(self.margin * w), int(self.margin * h)
        x2, y2 = int((1.0 - self.margin) * w), int((1.0 - self.margin) * h)
        cv2.rectangle(img, (x1, y1), (x2, y2), (180, 180, 180), 1)

        mode_text = "NO HAND"
        if lm is not None:
            mp_draw.draw_landmarks(img, lm, mp_hands.HAND_CONNECTIONS)
            state = self.fingers_state(lm)
            thumb_tip = lm.landmark[4]
            index_tip = lm.landmark[8]
            pinch_dist = math.hypot(thumb_tip.x - index_tip.x, thumb_tip.y - index_tip.y)
            cv2.circle(img, (int(index_tip.x * w), int(index_tip.y * h)), 9, (0, 255, 255), -1)
            now = time.time()

            if sum(state) == 5:
                mode_text = "PAUSE (PALM)"
                self.prev_x = self.prev_y = None
            elif state == [0, 1, 1, 0, 0]:
                mode_text = "RIGHT CLICK (V)"
                if now - self.last_right_click > self.click_cooldown:
                    pyautogui.rightClick()
                    self.last_right_click = now
                    self.last_action = "RIGHT CLICK"
            elif pinch_dist < self.click_threshold:
                mode_text = "LEFT CLICK (PINCH)"
                if now - self.last_left_click > self.click_cooldown:
                    pyautogui.click()
                    self.last_left_click = now
                    self.last_action = "LEFT CLICK"
            else:
                mode_text = "CURSOR MOVE (1 FINGER)"
                norm_x = self._clamp01(index_tip.x, self.margin, 1.0 - self.margin)
                norm_y = self._clamp01(index_tip.y, self.margin, 1.0 - self.margin)
                target_x = norm_x * self.screen_w
                target_y = norm_y * self.screen_h
                if self.prev_x is None or self.prev_y is None:
                    curr_x, curr_y = target_x, target_y
                else:
                    curr_x = self.prev_x + (target_x - self.prev_x) * self.smoothing
                    curr_y = self.prev_y + (target_y - self.prev_y) * self.smoothing
                pyautogui.moveTo(int(curr_x), int(curr_y))
                self.prev_x, self.prev_y = curr_x, curr_y
        else:
            self.prev_x = self.prev_y = None

        cv2.putText(img, f"Mouse: {mode_text}", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 255, 0), 2)
        if self.last_action:
            cv2.putText(img, f"Last: {self.last_action}", (20, 75), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 200, 255), 2)
        cv2.putText(img, "ESC - stop scenario", (20, h - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
        return img


class PowerPointScenario(BaseScenario):
    id = "powerpoint"
    title = "Управление PowerPoint"
    subtitle = "FIST: OPEN+MOUSE • PALM: SLIDES • V: F5"
    hint = "Кулак — открыть PPT и включить мышь для выбора файла, ладонь — перейти к слайдам, V — F5"

    TIP_IDS = [4, 8, 12, 16, 20]

    def __init__(
        self,
        history_len=10,
        swipe_threshold=0.20,
        cooldown=1.0,
        max_hold_time=3.0,
        smoothing=0.24,
        margin=0.14,
        click_threshold=0.055,
        click_cooldown=0.45,
        palm_exit_hold=0.25,
        pyautogui_pause=0.02,
    ):
        self.history_len = history_len
        self.swipe_threshold = swipe_threshold
        self.cooldown = cooldown
        self.max_hold_time = max_hold_time

        self.smoothing = smoothing
        self.margin = margin
        self.click_threshold = click_threshold
        self.click_cooldown = click_cooldown
        self.palm_exit_hold = palm_exit_hold
        self.screen_w, self.screen_h = pyautogui.size()

        pyautogui.PAUSE = pyautogui_pause
        self.reset()

    def reset(self):
        self.x_history = deque(maxlen=self.history_len)
        self.last_action_time = 0.0
        self.last_action = None
        self.armed = True
        self.armed_since = time.time()
        self.last_swipe_dir = 0
        self.fullscreen_triggered = False

        self.picking_presentation = False
        self.palm_since = None
        self.prev_mouse_x = None
        self.prev_mouse_y = None
        self.last_left_click = 0.0
        self.last_right_click = 0.0

    def fingers_state(self, lm):
        f = [1 if lm.landmark[self.TIP_IDS[0]].x < lm.landmark[self.TIP_IDS[0] - 1].x else 0]
        for tip in self.TIP_IDS[1:]:
            f.append(1 if lm.landmark[tip].y < lm.landmark[tip - 2].y else 0)
        return f

    @staticmethod
    def _clamp01(val, low, high):
        if high <= low:
            return 0.5
        return max(0.0, min(1.0, (val - low) / (high - low)))

    @staticmethod
    def is_ppt_running():
        try:
            out = subprocess.check_output("tasklist", shell=True).decode("cp866", errors="ignore")
            return "POWERPNT.EXE" in out.upper()
        except Exception:
            return False

    @staticmethod
    def find_ppt_hwnd():
        if not HAS_WIN32:
            return None
        found = []

        def enum_cb(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                cls_name = win32gui.GetClassName(hwnd)
                if "POWERPOINT" in title.upper() or cls_name.upper() in ("PPTFRAMECLASS", "SLIDESHOW"):
                    found.append(hwnd)

        win32gui.EnumWindows(enum_cb, None)
        return found[0] if found else None

    def bring_ppt_front(self, timeout=5.0):
        if not HAS_WIN32:
            return False
        deadline = time.time() + timeout
        while time.time() < deadline:
            hwnd = self.find_ppt_hwnd()
            if hwnd:
                try:
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE if win32gui.IsIconic(hwnd) else win32con.SW_SHOW)
                    pyautogui.keyDown("alt")
                    pyautogui.keyUp("alt")
                    win32gui.SetForegroundWindow(hwnd)
                    time.sleep(0.2)
                    return True
                except Exception:
                    pass
            time.sleep(0.2)
        return False

    def open_ppt(self):
        if not self.is_ppt_running():
            try:
                subprocess.Popen("start powerpnt", shell=True)
                time.sleep(2.5)
            except Exception as e:
                print("Ошибка запуска PowerPoint:", e)
                return
        self.bring_ppt_front(timeout=5.0)

    def start_fullscreen(self):
        if not self.is_ppt_running():
            self.open_ppt()
        else:
            self.bring_ppt_front(timeout=3.0)
        time.sleep(0.2)
        pyautogui.press("f5")

    def _move_and_click_mouse(self, img, lm, state, w, h, now):
        thumb_tip = lm.landmark[4]
        index_tip = lm.landmark[8]
        pinch_dist = math.hypot(thumb_tip.x - index_tip.x, thumb_tip.y - index_tip.y)
        cv2.circle(img, (int(index_tip.x * w), int(index_tip.y * h)), 9, (0, 255, 255), -1)

        if state == [0, 1, 1, 0, 0]:
            if now - self.last_right_click > self.click_cooldown:
                pyautogui.rightClick()
                self.last_right_click = now
                self.last_action = "PICK: RIGHT CLICK"
            return "PICK MOUSE: R-CLICK (V)", (255, 200, 0)

        if pinch_dist < self.click_threshold:
            if now - self.last_left_click > self.click_cooldown:
                pyautogui.click()
                self.last_left_click = now
                self.last_action = "PICK: OPEN FILE"
            return "PICK MOUSE: CLICK (PINCH)", (0, 255, 255)

        norm_x = self._clamp01(index_tip.x, self.margin, 1.0 - self.margin)
        norm_y = self._clamp01(index_tip.y, self.margin, 1.0 - self.margin)
        target_x = norm_x * self.screen_w
        target_y = norm_y * self.screen_h

        if self.prev_mouse_x is None or self.prev_mouse_y is None:
            curr_x, curr_y = target_x, target_y
        else:
            curr_x = self.prev_mouse_x + (target_x - self.prev_mouse_x) * self.smoothing
            curr_y = self.prev_mouse_y + (target_y - self.prev_mouse_y) * self.smoothing

        pyautogui.moveTo(int(curr_x), int(curr_y))
        self.prev_mouse_x, self.prev_mouse_y = curr_x, curr_y
        return "PICK MOUSE: MOVE (PALM to exit)", (0, 220, 255)

    def process_frame(self, img, lm, mp_hands, mp_draw):
        h, w, _ = img.shape
        now = time.time()
        gesture_text, color = "—", (200, 200, 200)

        if self.picking_presentation:
            x1, y1 = int(self.margin * w), int(self.margin * h)
            x2, y2 = int((1.0 - self.margin) * w), int((1.0 - self.margin) * h)
            cv2.rectangle(img, (x1, y1), (x2, y2), (0, 220, 255), 1)

        if lm is not None:
            mp_draw.draw_landmarks(img, lm, mp_hands.HAND_CONNECTIONS)
            state = self.fingers_state(lm)
            palm_x = lm.landmark[9].x

            if sum(state) == 0:
                self.palm_since = None
                gesture_text, color = "FIST -> Open PPT + Pick Mouse", (0, 0, 255)
                self.open_ppt()
                self.picking_presentation = True
                self.prev_mouse_x = self.prev_mouse_y = None
                self.x_history.clear()
                self.armed = False
                self.last_swipe_dir = 0
                self.fullscreen_triggered = False
                self.last_action = "OPEN PPT (PICK MODE)"

            elif self.picking_presentation:
                if sum(state) >= 4:
                    if self.palm_since is None:
                        self.palm_since = now
                    remaining = max(0.0, self.palm_exit_hold - (now - self.palm_since))
                    gesture_text, color = f"PALM -> Slide mode ({remaining:.1f}s)", (0, 255, 0)
                    if (now - self.palm_since) >= self.palm_exit_hold:
                        self.picking_presentation = False
                        self.palm_since = None
                        self.prev_mouse_x = self.prev_mouse_y = None
                        self.x_history.clear()
                        self.armed = True
                        self.armed_since = now
                        self.last_swipe_dir = 0
                        self.last_action = "SLIDE MODE READY"
                else:
                    self.palm_since = None
                    gesture_text, color = self._move_and_click_mouse(img, lm, state, w, h, now)

            elif state == [0, 1, 1, 0, 0]:
                if not self.fullscreen_triggered:
                    gesture_text, color = "V -> Fullscreen (F5)", (255, 0, 255)
                    self.start_fullscreen()
                    self.last_action = "FULLSCREEN (F5)"
                    self.fullscreen_triggered = True
                else:
                    gesture_text, color = "V (done)", (200, 100, 255)
                self.x_history.clear()

            elif sum(state) >= 4:
                self.fullscreen_triggered = False
                gesture_text = "PALM" + ("" if self.armed else " (reset hand)")
                color = (0, 255, 0) if self.armed else (0, 165, 255)
                self.x_history.append(palm_x)
                if self.armed and (now - self.armed_since) > self.max_hold_time:
                    self.x_history.clear()
                    self.armed_since = now
                if self.armed and len(self.x_history) == self.history_len:
                    dx = self.x_history[-1] - self.x_history[0]
                    if now - self.last_action_time > self.cooldown:
                        direction = -1 if dx < -self.swipe_threshold else (1 if dx > self.swipe_threshold else 0)
                        if direction != 0 and direction != self.last_swipe_dir:
                            pyautogui.press("right" if direction == -1 else "left")
                            self.last_action = "NEXT SLIDE" if direction == -1 else "PREV SLIDE"
                            self.last_action_time = now
                            self.last_swipe_dir = direction
                            self.x_history.clear()
                            self.armed = False
            else:
                self.fullscreen_triggered = False
                gesture_text = "PARTIAL"
                self.x_history.clear()
                self.armed = True
                self.armed_since = now
                self.last_swipe_dir = 0
        else:
            self.palm_since = None
            self.prev_mouse_x = self.prev_mouse_y = None
            if not self.picking_presentation:
                self.armed = True
                self.armed_since = now
                self.last_swipe_dir = 0
                self.fullscreen_triggered = False
                self.x_history.clear()

        mode_badge = "PICK MOUSE" if self.picking_presentation else "SLIDES"
        cv2.putText(img, f"[{mode_badge}] {gesture_text}", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.72, color, 2)
        if self.last_action:
            cv2.putText(img, f"Last: {self.last_action}", (20, 75), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 200, 255), 2)
        cv2.putText(img, "ESC - stop scenario", (20, h - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
        return img


class MediaScenario(BaseScenario):
    id = "media"
    title = "Медиа / Браузер"
    subtitle = "PALM: PLAY/PAUSE • 1 FINGER: VOL+ • V: VOL-"
    hint = "Ладонь — пауза/старт, 1 палец — громче, V — тише"

    TIP_IDS = [4, 8, 12, 16, 20]

    def __init__(self, cooldown=0.8):
        self.cooldown = cooldown
        self.reset()

    def reset(self):
        self.last_time = 0.0
        self.last_action = None

    def fingers_state(self, lm):
        f = [1 if lm.landmark[self.TIP_IDS[0]].x < lm.landmark[self.TIP_IDS[0] - 1].x else 0]
        for tip in self.TIP_IDS[1:]:
            f.append(1 if lm.landmark[tip].y < lm.landmark[tip - 2].y else 0)
        return f

    def process_frame(self, img, lm, mp_hands, mp_draw):
        h, _, _ = img.shape
        if lm is not None:
            mp_draw.draw_landmarks(img, lm, mp_hands.HAND_CONNECTIONS)
            state = self.fingers_state(lm)
            now = time.time()
            if now - self.last_time > self.cooldown:
                if sum(state) == 5:
                    pyautogui.press("space")
                    self.last_action = "PLAY / PAUSE"
                    self.last_time = now
                elif state == [0, 1, 0, 0, 0]:
                    pyautogui.press("volumeup")
                    self.last_action = "VOLUME +"
                    self.last_time = now
                elif state == [0, 1, 1, 0, 0]:
                    pyautogui.press("volumedown")
                    self.last_action = "VOLUME -"
                    self.last_time = now

        if self.last_action:
            cv2.putText(img, f"Last: {self.last_action}", (20, 45), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 255, 0), 2)
        cv2.putText(img, "ESC - stop scenario", (20, h - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
        return img


class ReaderScenario(BaseScenario):
    id = "reader"
    title = "Чтение PDF"
    subtitle = "SWIPE L/R: PAGES • PINCH: ZOOM • V: FIND"
    hint = "Взмах ладонью влево/вправо — страницы, щипок — зум (Ctrl+колёсо), V — поиск (Ctrl+F)"

    TIP_IDS = [4, 8, 12, 16, 20]

    def __init__(
        self,
        history_len=10,
        swipe_threshold=0.20,
        cooldown=0.9,
        zoom_cooldown=0.5,
        pinch_max_dist=0.095,
        zoom_delta_threshold=0.022,
        zoom_scroll_step=240,
        find_cooldown=1.2,
    ):
        self.history_len = history_len
        self.swipe_threshold = swipe_threshold
        self.cooldown = cooldown
        self.zoom_cooldown = zoom_cooldown
        self.pinch_max_dist = pinch_max_dist
        self.zoom_delta_threshold = zoom_delta_threshold
        self.zoom_scroll_step = zoom_scroll_step
        self.find_cooldown = find_cooldown
        self.reset()

    def reset(self):
        self.x_history = deque(maxlen=self.history_len)
        self.last_page_time = 0.0
        self.last_zoom_time = 0.0
        self.last_find_time = 0.0
        self.prev_pinch = None
        self.last_action = "READY"

    def fingers_state(self, lm):
        f = [1 if lm.landmark[self.TIP_IDS[0]].x < lm.landmark[self.TIP_IDS[0] - 1].x else 0]
        for tip in self.TIP_IDS[1:]:
            f.append(1 if lm.landmark[tip].y < lm.landmark[tip - 2].y else 0)
        return f

    def process_frame(self, img, lm, mp_hands, mp_draw):
        h, _, _ = img.shape
        now = time.time()

        if lm is not None:
            mp_draw.draw_landmarks(img, lm, mp_hands.HAND_CONNECTIONS)
            state = self.fingers_state(lm)
            thumb_tip = lm.landmark[4]
            index_tip = lm.landmark[8]
            palm_x = lm.landmark[9].x
            pinch_dist = math.hypot(thumb_tip.x - index_tip.x, thumb_tip.y - index_tip.y)

            if state == [0, 1, 1, 0, 0]:
                self.x_history.clear()
                self.prev_pinch = None
                if now - self.last_find_time > self.find_cooldown:
                    pyautogui.hotkey("ctrl", "f")
                    self.last_find_time = now
                    self.last_action = "FIND (CTRL+F)"
            elif pinch_dist < self.pinch_max_dist and sum(state[2:]) == 0:
                self.x_history.clear()
                if self.prev_pinch is not None and (now - self.last_zoom_time) > self.zoom_cooldown:
                    delta = pinch_dist - self.prev_pinch
                    if abs(delta) > self.zoom_delta_threshold:
                        pyautogui.keyDown("ctrl")
                        pyautogui.scroll(self.zoom_scroll_step if delta > 0 else -self.zoom_scroll_step)
                        pyautogui.keyUp("ctrl")
                        self.last_zoom_time = now
                        self.last_action = "ZOOM IN" if delta > 0 else "ZOOM OUT"
                self.prev_pinch = pinch_dist
            elif sum(state) >= 4:
                self.prev_pinch = None
                self.x_history.append(palm_x)
                if len(self.x_history) == self.history_len and (now - self.last_page_time) > self.cooldown:
                    dx = self.x_history[-1] - self.x_history[0]
                    if dx < -self.swipe_threshold:
                        pyautogui.press("pagedown")
                        self.last_page_time = now
                        self.last_action = "NEXT PAGE"
                        self.x_history.clear()
                    elif dx > self.swipe_threshold:
                        pyautogui.press("pageup")
                        self.last_page_time = now
                        self.last_action = "PREV PAGE"
                        self.x_history.clear()
            else:
                self.prev_pinch = None
                self.x_history.clear()
        else:
            self.prev_pinch = None
            self.x_history.clear()

        cv2.putText(img, f"Reader: {self.last_action}", (20, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (52, 211, 153), 2)
        cv2.putText(img, "ESC - stop scenario", (20, h - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
        return img


# ------------------ ВИДЖЕТЫ С КЭШИРОВАННОЙ ТЕНЬЮ И ВОЛНОЙ ------------------
class RippleCard(tk.Canvas):
    """Карточка сценария с защитой от зависаний при тройном/серийном клике."""

    def __init__(self, master, scenario, is_selected, on_click, **kwargs):
        super().__init__(master, height=86, bg="#ffffff", highlightthickness=0, cursor="hand2", **kwargs)
        self.scenario = scenario
        self.is_selected = is_selected
        self.on_click = on_click

        self.ripples = []
        self.sweep_start = None
        self.sweep_duration = 0.34
        self._anim_job = None
        self._destroyed = False

        self._bg_photo = None
        self._ripple_photo = None
        self._cached_size = (0, 0, None)
        self._box = None
        self._radius = None

        self.bind("<Configure>", lambda _e: self._redraw(now=time.time()))
        self.bind("<Button-1>", self._handle_click)
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, _event=None):
        self._destroyed = True
        self._cancel_anim()

    def _cancel_anim(self):
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None

    def set_selected(self, selected: bool):
        if self._destroyed:
            return
        changed = self.is_selected != selected
        self.is_selected = selected
        if changed:
            self._cached_size = (0, 0, None)
            if selected:
                self.sweep_start = time.time()
            self._ensure_anim()
            self._redraw(now=time.time())

    def _handle_click(self, event):
        if self._destroyed:
            return
        w = max(1, self.winfo_width())
        h = max(1, self.winfo_height())
        max_r = math.hypot(w, h) * 0.85
        now = time.time()

        self.ripples.append((event.x, event.y, now, max_r, 0.40))
        self.ripples.append((event.x, event.y, now + 0.07, max_r * 0.75, 0.40))
        if len(self.ripples) > 6:
            self.ripples = self.ripples[-6:]

        self._ensure_anim()
        if self.on_click:
            self.on_click(self.scenario)

    def _ensure_anim(self):
        if self._destroyed:
            return
        if self._anim_job is None:
            self._anim_job = self.after(16, self._tick)

    def _tick(self):
        self._anim_job = None
        if self._destroyed or not self.winfo_exists():
            return

        now = time.time()
        self.ripples = [r for r in self.ripples if (now - r[2]) < r[4]]
        sweep_active = self.sweep_start is not None and (now - self.sweep_start) < self.sweep_duration
        if not sweep_active:
            self.sweep_start = None

        self._redraw(now=now)

        if self.ripples or sweep_active:
            self._anim_job = self.after(20, self._tick)
        else:
            self._ripple_photo = None
            self.delete("wave")

    def _build_bg_image(self, w, h):
        scale = 2
        img = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))

        pad_x = 10 * scale
        pad_top = 6 * scale
        pad_bot = 12 * scale
        radius = 26 * scale
        box = [pad_x, pad_top, w * scale - pad_x, h * scale - pad_bot]

        shadow = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle(
            [box[0], box[1] + 4 * scale, box[2], box[3] + 5 * scale],
            radius=radius, fill=(15, 23, 42, 34 if self.is_selected else 20)
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(6 * scale))
        img = Image.alpha_composite(img, shadow)

        bg_hex = "#eef2ff" if self.is_selected else "#ffffff"
        border_hex = "#4f46e5" if self.is_selected else "#e2e8f0"
        ImageDraw.Draw(img).rounded_rectangle(
            box, radius=radius,
            fill=hex_to_rgba(bg_hex, 255),
            outline=hex_to_rgba(border_hex, 255),
            width=3 if self.is_selected else 2
        )
        return ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS)), box, radius

    def _build_wave_overlay(self, w, h, box, radius, now):
        sw, sh = max(40, w // 2), max(30, h // 2)
        layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)

        for rx, ry, start, max_r, dur in self.ripples:
            if now < start:
                continue
            t = min(1.0, (now - start) / dur)
            ease = 1.0 - (1.0 - t) ** 3
            r = max(4.0, ease * max_r * 0.5)
            alpha = int((1.0 - t) * 72)
            draw.ellipse(
                [rx * 0.5 - r, ry * 0.5 - r, rx * 0.5 + r, ry * 0.5 + r],
                fill=(79, 70, 229, alpha)
            )

        if self.sweep_start is not None:
            t = min(1.0, (now - self.sweep_start) / self.sweep_duration)
            ease = 1.0 - (1.0 - t) ** 2
            band_w = sw * 0.42
            cx = -band_w + ease * (sw + band_w * 2)
            alpha = int((1.0 - abs(t * 2 - 1.0)) * 65)
            draw.rectangle([cx - band_w * 0.5, 0, cx + band_w * 0.5, sh], fill=(99, 102, 241, alpha))

        layer = layer.filter(ImageFilter.GaussianBlur(5)).resize((w, h), Image.Resampling.BILINEAR)

        mask = Image.new("L", (w * 2, h * 2), 0)
        ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius, fill=255)
        mask = mask.resize((w, h), Image.Resampling.BILINEAR)

        r_alpha = layer.split()[3]
        layer.putalpha(Image.composite(r_alpha, Image.new("L", (w, h), 0), mask))
        return ImageTk.PhotoImage(layer)

    def _redraw(self, now=None):
        if self._destroyed or not self.winfo_exists():
            return
        if now is None:
            now = time.time()
        w = max(80, self.winfo_width())
        h = max(60, self.winfo_height())

        key = (w, h, self.is_selected)
        if key != self._cached_size:
            self._bg_photo, self._box, self._radius = self._build_bg_image(w, h)
            self._cached_size = key

        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._bg_photo, tags="bg")

        if (self.ripples or self.sweep_start is not None) and self._box is not None:
            self._ripple_photo = self._build_wave_overlay(w, h, self._box, self._radius, now)
            self.create_image(0, 0, anchor="nw", image=self._ripple_photo, tags="wave")

        title = self.scenario.title
        right_reserve = 104 if self.is_selected else 24
        max_chars = max(14, int((w - right_reserve - 24) / 8.5))
        if len(title) > max_chars:
            title = title[: max_chars - 1].rstrip() + "…"

        self.create_text(22, 26, anchor="w", text=title, fill="#0f172a", font=("Segoe UI", 11, "bold"), tags="content")
        if self.is_selected:
            self.create_rectangle(w - 94, 15, w - 22, 37, fill="#e0e7ff", outline="", tags="content")
            self.create_text(w - 58, 26, text="ВЫБРАН", fill="#4f46e5", font=("Segoe UI", 8, "bold"), tags="content")

        sub_color = "#4f46e5" if self.is_selected else "#64748b"
        self.create_text(22, 54, anchor="w", text=self.scenario.subtitle, fill=sub_color, font=("Segoe UI", 8, "bold"), tags="content")

        self.tag_lower("bg")
        if self.find_withtag("wave"):
            self.tag_raise("wave", "bg")
            self.tag_raise("content", "wave")
        else:
            self.tag_raise("content", "bg")


class RoundPowerButton(tk.Canvas):
    def __init__(self, master, on_click, size=270, **kwargs):
        super().__init__(master, width=size, height=size, bg="#f5f7fb", highlightthickness=0, cursor="hand2", **kwargs)
        self.size = size
        self.on_click = on_click
        self.active = False
        self.launch_progress = 0.0
        self._target_progress = 0.0
        self.ripples = []
        self._base_photo = None
        self._cached_active = None
        self._anim_job = None
        self._destroyed = False

        self.bind("<Button-1>", self._handle_click)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._rebuild_base_image()
        self._render_static()

    def _on_destroy(self, _event=None):
        self._destroyed = True
        self._cancel_anim()

    def _cancel_anim(self):
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None

    def set_active(self, active: bool):
        if self._destroyed:
            return
        self.active = active
        self._target_progress = 1.0 if active else 0.0
        now = time.time()
        self.ripples.append((self.size / 2, self.size / 2, now, 92, 0.55))
        if len(self.ripples) > 5:
            self.ripples = self.ripples[-5:]
        self._ensure_anim()

    def _handle_click(self, event):
        if self._destroyed:
            return
        now = time.time()
        self.ripples.append((event.x, event.y, now, 88, 0.42))
        if len(self.ripples) > 5:
            self.ripples = self.ripples[-5:]
        self._ensure_anim()
        if self.on_click:
            self.on_click()

    def _ensure_anim(self):
        if self._destroyed:
            return
        if self._anim_job is None:
            self._anim_job = self.after(20, self._tick)

    def _rebuild_base_image(self):
        s = self.size
        scale = 2
        w = h = s * scale
        cx = cy = w / 2

        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        r_btn = 92 * scale
        r_outer = 104 * scale

        shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).ellipse(
            [cx - r_btn, cy - r_btn + 10 * scale, cx + r_btn, cy + r_btn + 14 * scale],
            fill=(15, 23, 42, 46)
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(12 * scale))
        img = Image.alpha_composite(img, shadow)

        draw = ImageDraw.Draw(img)
        fill_hex = "#f0fdf4" if self.active else "#ffffff"
        ring_hex = "#22c55e" if self.active else "#cbd5e1"
        outer_hex = "#bbf7d0" if self.active else "#e2e8f0"
        icon_hex = "#16a34a" if self.active else "#0f172a"

        draw.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], outline=hex_to_rgba(outer_hex, 255), width=3 * scale)
        draw.ellipse([cx - r_btn, cy - r_btn, cx + r_btn, cy + r_btn], fill=hex_to_rgba(fill_hex, 255), outline=hex_to_rgba(ring_hex, 255), width=4 * scale)

        ir = 28 * scale
        draw.arc([cx - ir, cy - ir + 4 * scale, cx + ir, cy + ir + 4 * scale], start=125, end=415, fill=hex_to_rgba(icon_hex, 255), width=6 * scale)
        draw.line([cx, cy - ir - 4 * scale, cx, cy - 2 * scale], fill=hex_to_rgba(icon_hex, 255), width=6 * scale)

        self._base_photo = ImageTk.PhotoImage(img.resize((s, s), Image.Resampling.LANCZOS))
        self._cached_active = self.active

    def _render_static(self):
        if self._destroyed or not self.winfo_exists():
            return
        if self._cached_active != self.active or self._base_photo is None:
            self._rebuild_base_image()
        self.delete("base")
        self.create_image(self.size // 2, self.size // 2, image=self._base_photo, tags="base")
        self.tag_lower("base")

    def _tick(self):
        self._anim_job = None
        if self._destroyed or not self.winfo_exists():
            return

        now = time.time()
        diff = self._target_progress - self.launch_progress
        if abs(diff) > 0.02:
            self.launch_progress += diff * 0.22
        else:
            self.launch_progress = self._target_progress

        self.ripples = [r for r in self.ripples if (now - r[2]) < r[4]]
        self._render_static()

        self.delete("fx")
        cx = cy = self.size // 2

        if self.launch_progress > 0.05:
            wave_colors = ("#4ade80", "#86efac", "#bbf7d0", "#dcfce7")
            for idx in range(2):
                phase = ((now * 0.7) + idx * 0.5) % 1.0
                wr = 96 + phase * 30
                c_idx = min(len(wave_colors) - 1, int(phase * len(wave_colors)))
                self.create_oval(cx - wr, cy - wr, cx + wr, cy + wr, outline=wave_colors[c_idx], width=2, tags="fx")

        for rx, ry, start, max_r, dur in self.ripples:
            t = min(1.0, (now - start) / dur)
            r = max(8, (1.0 - (1.0 - t) ** 2) * max_r)
            self.create_oval(rx - r, ry - r, rx + r, ry + r, outline="#a5b4fc", width=1, tags="fx")

        needs_more = self.active or bool(self.ripples) or abs(self._target_progress - self.launch_progress) > 0.02
        if needs_more:
            self._anim_job = self.after(33, self._tick)
        else:
            self.delete("fx")


# ------------------ ПРИЛОЖЕНИЕ ------------------
ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")


class ScenarioApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        base_dir = os.path.dirname(os.path.abspath(__file__))
        self.logger = SessionLogger(base_dir)
        self.config_manager = ConfigManager(base_dir, self.logger)
        self.profile_manager = ProfileManager(self.config_manager, self.logger)
        self.telemetry = TelemetryExporter(base_dir, self.logger)
        self.diagnostics = SystemDiagnostics(base_dir)

        self.config_data = self.config_manager.load()
        app_cfg = self.config_data.get("app", {})

        self.title(app_cfg.get("title", "Gesture Scenarios"))
        self.geometry(app_cfg.get("geometry", "1060x660"))
        min_w, min_h = app_cfg.get("min_size", [900, 580])
        self.minsize(min_w, min_h)

        self.scenarios = []
        self._build_scenarios()

        default_id = app_cfg.get("default_scenario", self.scenarios[0].id)
        self.selected_scenario = next((s for s in self.scenarios if s.id == default_id), self.scenarios[0])
        self.cards = []

        self.is_running = False
        self.stop_event = threading.Event()
        self.worker_thread = None
        self.start_timestamp = None
        self._timer_job = None
        self._tools_win = None

        self._build_layout()
        self._render_scenario_list()
        self._update_right_panel()
        self._tick_timer()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_scenarios(self):
        sc_cfg = self.config_data.get("scenarios", {})
        sign_cfg = dict(sc_cfg.get("sign_words_db", {"db_path": "help.json"}))
        sign_cfg["logger"] = self.logger
        self.scenarios = [
            SignWordsDatabaseScenario(**sign_cfg),
            MouseScenario(**sc_cfg.get("mouse", {})),
            PowerPointScenario(**sc_cfg.get("powerpoint", {})),
            MediaScenario(**sc_cfg.get("media", {})),
            ReaderScenario(**sc_cfg.get("reader", {})),
        ]

    def _build_layout(self):
        self.grid_columnconfigure(0, weight=0, minsize=395)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        left_panel = ctk.CTkFrame(
            self, width=395, corner_radius=0,
            fg_color="#ffffff", border_width=1, border_color="#e2e8f0"
        )
        left_panel.grid(row=0, column=0, sticky="nsew")
        left_panel.grid_propagate(False)

        ctk.CTkLabel(
            left_panel, text="Сценарии",
            font=ctk.CTkFont(family="Segoe UI", size=24, weight="bold"),
            text_color="#0f172a", anchor="w"
        ).pack(fill="x", padx=24, pady=(24, 12))

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._render_scenario_list())

        ctk.CTkEntry(
            left_panel, textvariable=self.search_var,
            placeholder_text="Поиск сценария...",
            height=40, corner_radius=14,
            fg_color="#f1f5f9", border_color="#e2e8f0", border_width=1,
            text_color="#0f172a", font=ctk.CTkFont(family="Segoe UI", size=13)
        ).pack(fill="x", padx=24, pady=(0, 14))

        self.list_container = ctk.CTkScrollableFrame(left_panel, fg_color="transparent", corner_radius=0)
        self.list_container.pack(fill="both", expand=True, padx=12, pady=(0, 16))

        right_panel = ctk.CTkFrame(self, corner_radius=0, fg_color="#f5f7fb")
        right_panel.grid(row=0, column=1, sticky="nsew")
        right_panel.grid_rowconfigure(0, weight=0)
        right_panel.grid_rowconfigure(1, weight=1)
        right_panel.grid_columnconfigure(0, weight=1)

        top_bar = ctk.CTkFrame(right_panel, fg_color="transparent")
        top_bar.grid(row=0, column=0, sticky="ew", padx=28, pady=(22, 0))

        ctk.CTkButton(
            top_bar, text="Инструменты и лог",
            fg_color="#ffffff", hover_color="#eef2ff", text_color="#0f172a",
            border_width=1, border_color="#cbd5e1", corner_radius=14,
            height=32, font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self.open_tools_window
        ).pack(side="left")

        self.profile_badge = ctk.CTkLabel(
            top_bar, text=self._profile_badge_text(),
            fg_color="#e2e8f0", text_color="#334155",
            corner_radius=14, padx=14, pady=6,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold")
        )
        self.profile_badge.pack(side="right")

        center_box = ctk.CTkFrame(right_panel, fg_color="transparent")
        center_box.grid(row=1, column=0, sticky="nsew")
        center_box.grid_columnconfigure(0, weight=1)

        self.power_btn = RoundPowerButton(center_box, on_click=self.toggle_scenario, size=270)
        self.power_btn.grid(row=0, column=0, pady=(12, 4))

        self.status_label = ctk.CTkLabel(
            center_box, text="ОСТАНОВЛЕН", text_color="#64748b",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold")
        )
        self.status_label.grid(row=1, column=0, pady=(2, 2))

        self.timer_label = ctk.CTkLabel(
            center_box, text="00:00:00", text_color="#0f172a",
            font=ctk.CTkFont(family="Segoe UI", size=24, weight="bold")
        )
        self.timer_label.grid(row=2, column=0)

        self.active_title_label = ctk.CTkLabel(
            center_box, text="", text_color="#0f172a",
            font=ctk.CTkFont(family="Segoe UI", size=19, weight="bold")
        )
        self.active_title_label.grid(row=3, column=0, pady=(14, 4))

        self.hint_label = ctk.CTkLabel(
            center_box, text="", text_color="#64748b",
            font=ctk.CTkFont(family="Segoe UI", size=13),
            wraplength=470, justify="center", height=44
        )
        self.hint_label.grid(row=4, column=0)

        self.action_btn = ctk.CTkButton(
            center_box, text="Запустить сценарий",
            width=240, height=46, corner_radius=23,
            fg_color="#4f46e5", hover_color="#4338ca", text_color="#ffffff",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            command=self.toggle_scenario
        )
        self.action_btn.grid(row=5, column=0, pady=(18, 16))

    def _profile_badge_text(self):
        profile = self.config_data.get("app", {}).get("active_profile", "default")
        return f"CAMERA • {profile.upper()}"

    def open_tools_window(self):
        if self._tools_win is not None and self._tools_win.winfo_exists():
            self._tools_win.focus()
            return

        win = ctk.CTkToplevel(self)
        win.title("Инструменты и диагностика")
        win.geometry("680x500")
        self._tools_win = win

        top = ctk.CTkFrame(win, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 8))

        profile_var = tk.StringVar(value=self.config_data.get("app", {}).get("active_profile", "default"))
        ctk.CTkLabel(top, text="Профиль:", font=ctk.CTkFont(size=13, weight="bold")).pack(side="left", padx=(0, 8))
        ctk.CTkOptionMenu(
            top, values=self.profile_manager.list_profiles(), variable=profile_var,
            command=self._on_profile_change, width=160
        ).pack(side="left", padx=(0, 10))

        diag_box = ctk.CTkTextbox(win, height=130)
        diag_box.pack(fill="x", padx=16, pady=(0, 8))

        log_box = ctk.CTkTextbox(win, height=220)
        log_box.pack(fill="both", expand=True, padx=16, pady=(0, 10))
        log_box.insert("end", self.logger.get_text())

        def refresh_diag():
            cam_cfg = self.config_data.get("camera", {})
            report = self.diagnostics.run_check(
                cam_index=int(cam_cfg.get("index", 0)),
                backend_name=cam_cfg.get("backend", "CAP_DSHOW"),
            )
            diag_box.delete("1.0", "end")
            diag_box.insert("end", report)
            log_box.delete("1.0", "end")
            log_box.insert("end", self.logger.get_text())

        btns = ctk.CTkFrame(win, fg_color="transparent")
        btns.pack(fill="x", padx=16, pady=(0, 14))
        ctk.CTkButton(btns, text="Диагностика камеры", command=refresh_diag).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btns, text="Сохранить config.json",
            command=lambda: (self.config_manager.save(), refresh_diag())
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btns, text="Открыть папку exports",
            command=lambda: os.startfile(self.telemetry.export_dir) if os.name == "nt" else None
        ).pack(side="right")

        refresh_diag()

    def _on_profile_change(self, name):
        if self.is_running:
            messagebox.showinfo("Сценарий активен", "Остановите сценарий перед сменой профиля.")
            return
        self.profile_manager.apply_profile(name)
        self.config_data = self.config_manager.data
        self._build_scenarios()
        self.selected_scenario = next(
            (s for s in self.scenarios if s.id == self.selected_scenario.id), self.scenarios[0]
        )
        self.profile_badge.configure(text=self._profile_badge_text())

    def _render_scenario_list(self):
        for c in self.cards:
            c._cancel_anim()
        for w in self.list_container.winfo_children():
            w.destroy()
        self.cards.clear()

        query = self.search_var.get().strip().lower()
        filtered = [s for s in self.scenarios if not query or query in s.title.lower() or query in s.hint.lower()]

        for sc in filtered:
            is_selected = (sc.id == self.selected_scenario.id)
            card = RippleCard(self.list_container, sc, is_selected=is_selected, on_click=self.select_scenario)
            card.pack(fill="x", pady=4, padx=4)
            self.cards.append(card)

    def select_scenario(self, scenario):
        if self.is_running:
            messagebox.showinfo("Сценарий активен", "Сначала остановите текущий сценарий, чтобы переключиться.")
            return
        self.selected_scenario = scenario
        for c in self.cards:
            c.set_selected(c.scenario.id == scenario.id)
        self._update_right_panel()

    def _update_right_panel(self):
        self.active_title_label.configure(text=self.selected_scenario.title)
        self.hint_label.configure(text=self.selected_scenario.hint)
        self.power_btn.set_active(self.is_running)

        if self.is_running:
            self.status_label.configure(text="АКТИВЕН", text_color="#16a34a")
            self.action_btn.configure(text="Остановить", fg_color="#dc2626", hover_color="#b91c1c")
        else:
            self.status_label.configure(text="ОСТАНОВЛЕН", text_color="#64748b")
            self.action_btn.configure(text="Запустить сценарий", fg_color="#4f46e5", hover_color="#4338ca")

    def toggle_scenario(self):
        if not self.is_running:
            self._start_worker()
        else:
            self._stop_worker()

    def _start_worker(self):
        self.selected_scenario.reset()
        self.stop_event.clear()
        self.is_running = True
        self.start_timestamp = time.time()
        self.logger.log("INFO", f"Запуск сценария: {self.selected_scenario.title}")
        self._update_right_panel()
        self.worker_thread = threading.Thread(target=self._camera_loop, daemon=True)
        self.worker_thread.start()

    def _stop_worker(self):
        if self.is_running and self.start_timestamp is not None:
            elapsed = time.time() - self.start_timestamp
            self.telemetry.record_session(
                self.selected_scenario.id,
                self.selected_scenario.title,
                elapsed,
                status="stopped",
            )
        self.stop_event.set()
        self.is_running = False
        self.start_timestamp = None
        self.timer_label.configure(text="00:00:00")
        self._update_right_panel()

    def _camera_loop(self):
        mp_hands = mp.solutions.hands
        mp_draw = mp.solutions.drawing_utils

        cam_cfg = self.config_data.get("camera", {})
        stop_key = int(self.config_data.get("hotkeys", {}).get("stop_key", 27))
        cam_index = int(cam_cfg.get("index", 0))
        backend = cv2.CAP_DSHOW if cam_cfg.get("backend", "CAP_DSHOW") == "CAP_DSHOW" else 0
        flip_h = bool(cam_cfg.get("flip_horizontal", True))

        cap = cv2.VideoCapture(cam_index, backend)
        if not cap.isOpened():
            self.logger.log("ERROR", f"Не удалось открыть камеру (индекс {cam_index})")
            self.after(0, lambda: messagebox.showerror("Ошибка камеры", f"Не удалось открыть камеру (индекс {cam_index})."))
            self.after(0, self._stop_worker)
            return

        scenario = self.selected_scenario
        window_name = f"Scenario: {scenario.title}"

        try:
            with mp_hands.Hands(
                max_num_hands=int(cam_cfg.get("max_num_hands", 1)),
                min_detection_confidence=float(cam_cfg.get("min_detection_confidence", 0.6)),
                min_tracking_confidence=float(cam_cfg.get("min_tracking_confidence", 0.6)),
            ) as hands:
                while not self.stop_event.is_set():
                    ok, img = cap.read()
                    if not ok:
                        break
                    if flip_h:
                        img = cv2.flip(img, 1)
                    results = hands.process(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
                    lm = results.multi_hand_landmarks[0] if results.multi_hand_landmarks else None
                    img = scenario.process_frame(img, lm, mp_hands, mp_draw)
                    cv2.imshow(window_name, img)
                    key = cv2.waitKey(1) & 0xFF
                    if key == stop_key:
                        break
        finally:
            cap.release()
            cv2.destroyAllWindows()
            self.after(0, self._stop_worker)

    def _tick_timer(self):
        self._timer_job = None
        if self.is_running and self.start_timestamp is not None:
            elapsed = int(time.time() - self.start_timestamp)
            self.timer_label.configure(text=f"{elapsed // 3600:02d}:{(elapsed % 3600) // 60:02d}:{elapsed % 60:02d}")
        self._timer_job = self.after(500, self._tick_timer)

    def _on_close(self):
        self._stop_worker()
        if self._timer_job is not None:
            try:
                self.after_cancel(self._timer_job)
            except tk.TclError:
                pass
            self._timer_job = None
        for c in self.cards:
            c._cancel_anim()
        self.power_btn._cancel_anim()
        self.destroy()


if __name__ == "__main__":
    app = ScenarioApp()
    app.mainloop()