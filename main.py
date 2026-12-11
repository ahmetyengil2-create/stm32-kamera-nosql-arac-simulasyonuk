import os
import urllib.request
import cv2
import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision
import numpy as np
import serial
import time
import math
import random
from datetime import datetime
from tinydb import TinyDB

# ==========================================
# 1. AYARLAR VE STM32 SERI PORT BAGLANTISI
# ==========================================
SERIAL_PORT = "COM9"
BAUD_RATE = 115200

try:
    stm32 = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=0.01)
    time.sleep(2)
    print(f"[STM32] Baglanti basarili: {SERIAL_PORT}")
except Exception as e:
    print(f"[UYARI] STM32 baglanamadi ({e}). Simulasyon modunda calisiyor...")
    stm32 = None

def stm32_komut_gonder(karakter):
    if stm32 and stm32.is_open:
        try:
            stm32.write(karakter.encode('utf-8'))
        except Exception:
            pass

def stm32_buton_oku():
    if stm32 and stm32.in_waiting > 0:
        try:
            veri = stm32.read(stm32.in_waiting).decode('utf-8', errors='ignore')
            if 'B' in veri:
                return True
        except Exception:
            pass
    return False

# ==========================================
# 2. NOSQL VERITABANI (TINYDB) ISLEMLERI
# ==========================================
db = TinyDB("oyun_veritabani.json", indent=4)
ayarlar_tablosu = db.table("ayarlar")
skorlar_tablosu = db.table("skorlar")

def ayarlari_yukle():
    """NoSQL veritabanindan arac hizi ve hassasiyet ayarlarini okur."""
    kayitlar = ayarlar_tablosu.all()
    if not kayitlar:
        varsayilan = {
            "arac_hizi": 7,
            "direksiyon_hassasiyeti": 1.15,
            "baslangic_cani": 3
        }
        ayarlar_tablosu.insert(varsayilan)
        return varsayilan
    return kayitlar[0]

def skoru_kaydet_ve_sirala(skor, sure_sn, mod):
    """Oyun bitince skoru NoSQL'e yazar ve En Yuksek 5 Skoru okur."""
    skorlar_tablosu.insert({
        "skor": skor,
        "sure_sn": round(sure_sn, 1),
        "kontrol_modu": mod,
        "tarih": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    })
    tum_skorlar = skorlar_tablosu.all()
    sirali = sorted(tum_skorlar, key=lambda x: x["skor"], reverse=True)
    return sirali[:5]

# ==========================================
# 3. MEDIAPIPE TASKS KURULUMU (CIFT EL DESTEKLI)
# ==========================================
HAND_MODEL = "hand_landmarker.task"
FACE_MODEL = "face_landmarker.task"

if not os.path.exists(HAND_MODEL):
    urllib.request.urlretrieve(
        "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task",
        HAND_MODEL
    )

if not os.path.exists(FACE_MODEL):
    urllib.request.urlretrieve(
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
        FACE_MODEL
    )

hand_detector = vision.HandLandmarker.create_from_options(
    vision.HandLandmarkerOptions(
        base_options=python.BaseOptions(model_asset_path=HAND_MODEL),
        num_hands=2,  # Direksiyon tutusu icin 2 el algilama
        min_hand_detection_confidence=0.55,
        min_tracking_confidence=0.55
    )
)

face_detector = vision.FaceLandmarker.create_from_options(
    vision.FaceLandmarkerOptions(
        base_options=python.BaseOptions(model_asset_path=FACE_MODEL),
        num_faces=1,
        min_face_detection_confidence=0.6,
        min_tracking_confidence=0.6
    )
)

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20)
]

def basparmak_kalkik_mi(lms):
    """Basparmagin yumruktan yukari kaldirilip kaldirilmadigini kontrol eder."""
    el_boyu = math.hypot(lms[9].x - lms[0].x, lms[9].y - lms[0].y)
    if el_boyu < 0.01:
        return False

    # Basparmak ucu (4) ile isaret parmagi orta eklemi (6) ve orta parmak koku (9) mesafesi
    mesafe_isaret = math.hypot(lms[4].x - lms[6].x, lms[4].y - lms[6].y) / el_boyu
    mesafe_orta = math.hypot(lms[4].x - lms[9].x, lms[4].y - lms[9].y) / el_boyu
    yukari_fark = (lms[5].y - lms[4].y) / el_boyu

    return (mesafe_isaret > 0.72 and mesafe_orta > 0.78) or (yukari_fark > 0.45 and mesafe_isaret > 0.62)

# ==========================================
# 4. SANAL OYUN MOTORU AYARLARI
# ==========================================
W, H = 960, 640
YOL_SOL, YOL_SAG = 240, 720
YOL_ORTA = (YOL_SOL + YOL_SAG) // 2
MAX_YATAY_KAYMA = (YOL_SAG - YOL_SOL) // 2 - 36

SERIT_GENISLIK = (YOL_SAG - YOL_SOL) // 3
SERIT_MERKEZLERI = [
    YOL_SOL + SERIT_GENISLIK // 2,
    YOL_SOL + SERIT_GENISLIK + SERIT_GENISLIK // 2,
    YOL_SAG - SERIT_GENISLIK // 2
]

TRAFIK_RENKLERI = [
    (40, 60, 235),   # Kirmizi Spor
    (235, 140, 30),  # Mavi Sedan
    (30, 190, 240),  # Sari Taksi
    (200, 70, 200),  # Mor Coupe
    (220, 220, 220)  # Beyaz SUV
]

ayarlar = ayarlari_yukle()
kontrol_modu = "EL"  # Varsayilan: Cift Elli Direksiyon Modu (M ile KAFA moduna gecer)
referans_kafa_egimi = None

def araba_ciz(ekran, cx, cy, govde_rengi, oyuncu_mu=False, turbo=False, fren=False, geri=False):
    """Kusbakisi detayli arac cizer."""
    cv2.rectangle(ekran, (cx - 31, cy - 30), (cx - 25, cy - 12), (15, 15, 15), -1)
    cv2.rectangle(ekran, (cx + 25, cy - 30), (cx + 31, cy - 12), (15, 15, 15), -1)
    cv2.rectangle(ekran, (cx - 31, cy + 12), (cx - 25, cy + 30), (15, 15, 15), -1)
    cv2.rectangle(ekran, (cx + 25, cy + 12), (cx + 31, cy + 30), (15, 15, 15), -1)

    cv2.rectangle(ekran, (cx - 27, cy - 42), (cx + 27, cy + 42), govde_rengi, -1)
    cv2.rectangle(ekran, (cx - 27, cy - 42), (cx + 27, cy + 42), (255, 255, 255) if oyuncu_mu else (20, 20, 25), 2)

    cv2.rectangle(ekran, (cx - 20, cy - 22), (cx + 20, cy - 2), (25, 30, 40), -1)
    cv2.rectangle(ekran, (cx - 18, cy + 14), (cx + 18, cy + 28), (25, 30, 40), -1)

    if oyuncu_mu:
        cv2.rectangle(ekran, (cx - 22, cy - 42), (cx - 12, cy - 38), (200, 255, 255), -1)
        cv2.rectangle(ekran, (cx + 12, cy - 42), (cx + 22, cy - 38), (200, 255, 255), -1)
        if geri:
            cv2.rectangle(ekran, (cx - 22, cy + 38), (cx - 10, cy + 43), (255, 255, 255), -1)
            cv2.rectangle(ekran, (cx + 10, cy + 38), (cx + 22, cy + 43), (255, 255, 255), -1)
        elif fren:
            cv2.rectangle(ekran, (cx - 24, cy + 38), (cx - 8, cy + 44), (0, 0, 255), -1)
            cv2.rectangle(ekran, (cx + 8, cy + 38), (cx + 24, cy + 44), (0, 0, 255), -1)
        if turbo:
            cv2.circle(ekran, (cx, cy), 62, (255, 255, 0), 3)

def oyunu_sifirla():
    global ayarlar
    ayarlar = ayarlari_yukle()
    stm32_komut_gonder('3')
    return {
        "arac_x": float(YOL_ORTA),
        "arac_y": 515.0,
        "can": ayarlar["baslangic_cani"],
        "skor": 0,
        "baslangic_zamani": time.time(),
        "hayatta_kalma": 0.0,
        "engeller": [],
        "son_engel_seridi": -1,
        "yol_cizgi_y": 0.0,
        "mesafe_sayaci": 250.0,
        "turbo_bitis": 0.0,
        "oyun_bitti": False,
        "top_skorlar": [],
        "son_led_durumu": '3'
    }

durum = oyunu_sifirla()
cap = cv2.VideoCapture(0)

while True:
    ret, cam_frame = cap.read()
    if not ret:
        break

    cam_frame = cv2.flip(cam_frame, 1)
    h_cam, w_cam, _ = cam_frame.shape
    rgb_frame = cv2.cvtColor(cam_frame, cv2.COLOR_BGR2RGB)
    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)

    yatay_yon = 0.0
    dikey_gaz = 0.0
    el_durum_etiketi = "EL BEKLENIYOR"

    # --- KAMERADAN EL (DIREKSIYON) VEYA KAFA HAREKETI AL ---
    if kontrol_modu == "EL":
        res = hand_detector.detect(mp_image)
        if res.hand_landmarks:
            # Elleri iskelet cizgileriyle goster
            for lms in res.hand_landmarks:
                for p1, p2 in HAND_CONNECTIONS:
                    x1, y1 = int(lms[p1].x * w_cam), int(lms[p1].y * h_cam)
                    x2, y2 = int(lms[p2].x * w_cam), int(lms[p2].y * h_cam)
                    cv2.line(cam_frame, (x1, y1), (x2, y2), (0, 255, 180), 2)
                # Basparmak ucunu vurgula
                bx, by = int(lms[4].x * w_cam), int(lms[4].y * h_cam)
                kalkik = basparmak_kalkik_mi(lms)
                cv2.circle(cam_frame, (bx, by), 8, (0, 0, 255) if kalkik else (0, 255, 0), -1)

            # CIFT EL DIREKSIYON MODU
            if len(res.hand_landmarks) >= 2:
                sirali_eller = sorted(res.hand_landmarks, key=lambda l: l[9].x)
                sol_el, sag_el = sirali_eller[0], sirali_eller[1]

                # Iki elin merkez koordinatlari
                sx, sy = int(sol_el[9].x * w_cam), int(sol_el[9].y * h_cam)
                dx_px, dy_px = int(sag_el[9].x * w_cam), int(sag_el[9].y * h_cam)

                # Kamera uzerine sanal direksiyon cizimi
                merkez_x, merkez_y = (sx + dx_px) // 2, (sy + dy_px) // 2
                yaricap = max(20, int(math.hypot(dx_px - sx, dy_px - sy) // 2))
                cv2.circle(cam_frame, (merkez_x, merkez_y), yaricap, (0, 215, 255), 3)
                cv2.line(cam_frame, (sx, sy), (dx_px, dy_px), (0, 215, 255), 3)

                # Direksiyon acisi (Sol el asagi/Sag el yukari -> Sola, tersi -> Saga)
                aci_rad = math.atan2(sag_el[9].y - sol_el[9].y, sag_el[9].x - sol_el[9].x)
                ham_yatay = (math.degrees(aci_rad) / 38.0) * ayarlar["direksiyon_hassasiyeti"]
                yatay_yon = max(-1.0, min(1.0, ham_yatay))

                # Tam yumruk = Tam Hiz | Basparmak kalkik = Yavaslama
                sol_basparmak = basparmak_kalkik_mi(sol_el)
                sag_basparmak = basparmak_kalkik_mi(sag_el)

                if sol_basparmak or sag_basparmak:
                    dikey_gaz = -0.42  # Yavaslama / Fren
                    el_durum_etiketi = "BASPARMAK: YAVAS"
                else:
                    dikey_gaz = 0.85   # Tam yumruk = Tam Hiz
                    el_durum_etiketi = "YUMRUK: TAM HIZ"

            # TEK EL YEDEK MODU (Bir el kadrajdan cikarsa kontrol kaybolmasin)
            else:
                tek_el = res.hand_landmarks[0]
                aci_rad = math.atan2(tek_el[9].x - tek_el[0].x, -(tek_el[9].y - tek_el[0].y))
                ham_yatay = (math.degrees(aci_rad) / 35.0) * ayarlar["direksiyon_hassasiyeti"]
                yatay_yon = max(-1.0, min(1.0, ham_yatay))
                if basparmak_kalkik_mi(tek_el):
                    dikey_gaz = -0.42
                    el_durum_etiketi = "TEK EL: YAVAS"
                else:
                    dikey_gaz = 0.50
                    el_durum_etiketi = "TEK EL: SURUS"

    else:  # KAFA MODU
        res = face_detector.detect(mp_image)
        if res.face_landmarks:
            lms = res.face_landmarks[0]
            burun, alin, cene = lms[1], lms[10], lms[152]
            sol_goz, sag_goz = lms[33], lms[263]

            bx, by = int(burun.x * w_cam), int(burun.y * h_cam)
            gx1, gy1 = int(sol_goz.x * w_cam), int(sol_goz.y * h_cam)
            gx2, gy2 = int(sag_goz.x * w_cam), int(sag_goz.y * h_cam)
            cv2.line(cam_frame, (gx1, gy1), (gx2, gy2), (0, 255, 255), 2)
            cv2.circle(cam_frame, (bx, by), 6, (0, 255, 0), -1)

            goz_orta_x = (sol_goz.x + sag_goz.x) / 2.0
            goz_mesafe = max(0.01, abs(sag_goz.x - sol_goz.x))
            yaw = (burun.x - goz_orta_x) / goz_mesafe
            roll = math.atan2(sag_goz.y - sol_goz.y, sag_goz.x - sol_goz.x)
            ham_yatay = ((yaw * 1.9) + (roll * 1.5)) * ayarlar["direksiyon_hassasiyeti"]
            yatay_yon = max(-1.0, min(1.0, ham_yatay))

            yuz_yukseklik = max(0.01, abs(cene.y - alin.y))
            goz_orta_y = (sol_goz.y + sag_goz.y) / 2.0
            burun_oran = (burun.y - goz_orta_y) / yuz_yukseklik

            if referans_kafa_egimi is None:
                referans_kafa_egimi = burun_oran

            fark = referans_kafa_egimi - burun_oran
            dikey_gaz = max(-1.0, min(1.0, fark * 11.0))

    if abs(yatay_yon) < 0.06:
        yatay_yon = 0.0

    # --- STM32 BUTON KONTROLU (TURBO / KALKAN) ---
    if stm32_buton_oku() and not durum["oyun_bitti"]:
        durum["turbo_bitis"] = time.time() + 3.0

    # --- SANAL YOL CIZIMI ---
    ekran = np.zeros((H, W, 3), dtype=np.uint8)
    ekran[:] = (22, 26, 34)

    cv2.rectangle(ekran, (YOL_SOL, 0), (YOL_SAG, H), (45, 48, 56), -1)
    cv2.line(ekran, (YOL_SOL, 0), (YOL_SOL, H), (0, 215, 255), 5)
    cv2.line(ekran, (YOL_SAG, 0), (YOL_SAG, H), (0, 215, 255), 5)

    simdi = time.time()
    turbo_aktif = simdi < durum["turbo_bitis"]

    zorluk = min(1.0, durum["skor"] / 1200.0)
    zorluk_seviyesi = 1 + int(zorluk * 4)

    vites_metni = "NORMAL"
    vites_renk = (220, 220, 220)
    fren_aktif = False
    geri_aktif = False
    hedef_y = 515.0

    if not durum["oyun_bitti"]:
        durum["hayatta_kalma"] = simdi - durum["baslangic_zamani"]
        temel_hiz = ayarlar["arac_hizi"] + (zorluk * 4.5)

        if turbo_aktif:
            hiz = temel_hiz * 1.65
            vites_metni = "KALKAN TURBO!"
            vites_renk = (255, 255, 0)
            hedef_y = 460.0
        elif dikey_gaz > 0.25:
            hiz = temel_hiz * (1.0 + dikey_gaz * 0.7)
            vites_metni = "TAM HIZ (GAZ)"
            vites_renk = (0, 255, 140)
            hedef_y = 465.0
        elif dikey_gaz < -0.55 and kontrol_modu == "KAFA":
            hiz = -4.5
            vites_metni = "GERI VITES [R]"
            vites_renk = (0, 140, 255)
            geri_aktif = True
            hedef_y = 570.0
        elif dikey_gaz < -0.22:
            hiz = temel_hiz * 0.35
            vites_metni = "YAVAS (FREN)"
            vites_renk = (0, 80, 255)
            fren_aktif = True
            hedef_y = 550.0
        else:
            hiz = temel_hiz

        durum["arac_y"] += (hedef_y - durum["arac_y"]) * 0.15
        hedef_x = YOL_ORTA + (yatay_yon * MAX_YATAY_KAYMA)
        durum["arac_x"] += (hedef_x - durum["arac_x"]) * 0.22

        # Akan yol serit cizgileri
        durum["yol_cizgi_y"] = (durum["yol_cizgi_y"] + hiz) % 80
        serit_x1 = YOL_SOL + SERIT_GENISLIK
        serit_x2 = YOL_SOL + SERIT_GENISLIK * 2
        for y in range(int(durum["yol_cizgi_y"]) - 80, H, 80):
            cv2.rectangle(ekran, (serit_x1 - 3, y), (serit_x1 + 3, y + 42), (210, 210, 210), -1)
            cv2.rectangle(ekran, (serit_x2 - 3, y), (serit_x2 + 3, y + 42), (210, 210, 210), -1)

        # Baslangicta seyrek, sonra giderek siklasan trafik uretimi
        spawn_mesafesi = 470.0 - (zorluk * 230.0)

        if hiz > 0:
            durum["mesafe_sayaci"] += hiz
            if durum["mesafe_sayaci"] >= spawn_mesafesi:
                durum["mesafe_sayaci"] = 0.0

                if durum["skor"] < 250:
                    dolu_serit_sayisi = 1
                elif durum["skor"] < 700:
                    dolu_serit_sayisi = random.choices([1, 2], weights=[0.75, 0.25])[0]
                else:
                    dolu_serit_sayisi = random.choices([1, 2], weights=[0.45, 0.55])[0]

                aday_seritler = [0, 1, 2]
                if dolu_serit_sayisi == 1 and durum["son_engel_seridi"] in aday_seritler:
                    aday_seritler.remove(durum["son_engel_seridi"])

                secilen_seritler = random.sample(aday_seritler, k=dolu_serit_sayisi)
                durum["son_engel_seridi"] = secilen_seritler[0]

                for s_idx in secilen_seritler:
                    renk = random.choice(TRAFIK_RENKLERI)
                    durum["engeller"].append([SERIT_MERKEZLERI[s_idx], -60.0, renk])

        # Trafik araclarini hareket ettir ve carpisma kontrolu yap
        kalan_engeller = []
        ax_int, ay_int = int(durum["arac_x"]), int(durum["arac_y"])

        for ex, ey, renk in durum["engeller"]:
            ey += hiz
            if ey < -140:
                ey = -140

            carpti = abs(ex - ax_int) < 44 and abs(ey - ay_int) < 70

            if carpti:
                if turbo_aktif:
                    durum["skor"] += 30
                else:
                    durum["can"] -= 1
                    if durum["can"] <= 0:
                        durum["can"] = 0
                        durum["oyun_bitti"] = True
                        stm32_komut_gonder('0')
                        durum["top_skorlar"] = skoru_kaydet_ve_sirala(
                            durum["skor"], durum["hayatta_kalma"], kontrol_modu
                        )
            elif ey < H + 60:
                kalan_engeller.append([ex, ey, renk])
                araba_ciz(ekran, int(ex), int(ey), renk, oyuncu_mu=False)
            else:
                durum["skor"] += 15 if dikey_gaz > 0.25 else 10

        durum["engeller"] = kalan_engeller

        if not durum["oyun_bitti"]:
            hedef_led = 'T' if turbo_aktif else str(durum["can"])
            if hedef_led != durum["son_led_durumu"]:
                stm32_komut_gonder(hedef_led)
                durum["son_led_durumu"] = hedef_led
    else:
        serit_x1 = YOL_SOL + SERIT_GENISLIK
        serit_x2 = YOL_SOL + SERIT_GENISLIK * 2
        for y in range(0, H, 80):
            cv2.rectangle(ekran, (serit_x1 - 3, y), (serit_x1 + 3, y + 42), (120, 120, 120), -1)
            cv2.rectangle(ekran, (serit_x2 - 3, y), (serit_x2 + 3, y + 42), (120, 120, 120), -1)

    # --- OYUNCU ARACINI CIZ ---
    ax_int, ay_int = int(durum["arac_x"]), int(durum["arac_y"])
    arac_rengi = (255, 220, 0) if turbo_aktif else (0, 230, 118)
    araba_ciz(ekran, ax_int, ay_int, arac_rengi,
               oyuncu_mu=True, turbo=turbo_aktif, fren=fren_aktif, geri=geri_aktif)

    if not durum["oyun_bitti"] and (dikey_gaz > 0.25 or turbo_aktif):
        cv2.circle(ekran, (ax_int - 12, ay_int + 48), random.randint(4, 8), (0, 165, 255), -1)
        cv2.circle(ekran, (ax_int + 12, ay_int + 48), random.randint(4, 8), (0, 165, 255), -1)

    # --- SOL PANEL: TELEMETRI ---
    cv2.putText(ekran, f"SKOR: {durum['skor']}", (18, 45), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 255, 180), 2)
    cv2.putText(ekran, f"CAN: {durum['can']}", (18, 85), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 100, 255), 2)
    cv2.putText(ekran, f"SURE: {durum['hayatta_kalma']:.1f}s", (18, 125), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (220, 220, 220), 2)

    cv2.putText(ekran, f"VITES: {vites_metni}", (18, 175), cv2.FONT_HERSHEY_SIMPLEX, 0.62, vites_renk, 2)
    cv2.putText(ekran, f"DIREKSIYON: {int(yatay_yon * 100):+d}%", (18, 210), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 200, 0), 2)
    cv2.putText(ekran, f"TRAFIK SEVIYE: {zorluk_seviyesi}/5", (18, 245), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (180, 220, 255), 2)

    cv2.putText(ekran, f"MOD [M]: {kontrol_modu}", (18, 295), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1)
    if kontrol_modu == "EL":
        cv2.putText(ekran, el_durum_etiketi, (18, 325), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 180), 1)
    else:
        cv2.putText(ekran, "Kafa Kalibre: [C]", (18, 325), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (150, 220, 255), 1)
    cv2.putText(ekran, "STM32 Buton: Kalkan", (18, 355), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (160, 160, 160), 1)

    # --- SAG ALT KOSE: KAMERA ONIZLEMESI ---
    kucuk_cam = cv2.resize(cam_frame, (210, 158))
    ekran[H - 175:H - 17, W - 220:W - 10] = kucuk_cam
    cv2.rectangle(ekran, (W - 220, H - 175), (W - 10, H - 17), (0, 215, 255), 2)

    # --- OYUN BITTI EKRANI & NOSQL EN YUKSEK SKORLAR ---
    if durum["oyun_bitti"]:
        overlay = ekran.copy()
        cv2.rectangle(overlay, (250, 120), (710, 510), (15, 15, 25), -1)
        cv2.addWeighted(overlay, 0.88, ekran, 0.12, 0, ekran)
        cv2.rectangle(ekran, (250, 120), (710, 510), (0, 80, 255), 3)

        cv2.putText(ekran, "OYUN BITTI!", (375, 175), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 80, 255), 3)
        cv2.putText(ekran, f"Skorunuz: {durum['skor']}  |  Sure: {durum['hayatta_kalma']:.1f} sn",
                    (305, 215), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2)

        cv2.putText(ekran, "--- EN YUKSEK SKORLAR (NoSQL) ---", (295, 265),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 200), 2)

        for idx, kayit in enumerate(durum["top_skorlar"], start=1):
            satir = f"{idx}. Skor: {kayit['skor']} | {kayit['sure_sn']}s | {kayit['kontrol_modu']}"
            cv2.putText(ekran, satir, (315, 270 + idx * 32), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (230, 230, 230), 1)

        cv2.putText(ekran, "Tekrar Oynamak Icin [R]  |  Cikis [Q]", (295, 480),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 220, 0), 2)

    cv2.imshow("STM32 + Kamera + NoSQL Sanal Arac Simulasyonu", ekran)

    tus = cv2.waitKey(16) & 0xFF
    if tus == ord('q'):
        break
    elif tus == ord('m'):
        kontrol_modu = "KAFA" if kontrol_modu == "EL" else "EL"
    elif tus == ord('c'):
        referans_kafa_egimi = None
    elif tus == ord('r') and durum["oyun_bitti"]:
        durum = oyunu_sifirla()
    elif tus == ord(' ') and not durum["oyun_bitti"]:
        durum["turbo_bitis"] = time.time() + 3.0

stm32_komut_gonder('0')
cap.release()
cv2.destroyAllWindows()
if stm32:
    stm32.close()