# راه‌اندازی NOVAGRAM با Render و Supabase

## ۱) Supabase
در پروژهٔ خود: SQL Editor → محتوای فایل `supabase.sql` را بچسبانید و Run بزنید.
از Project Settings دو مقدار بردارید: **Project URL** و کلید **service_role** (یا Secret key).
این کلید را فقط در Render بگذارید؛ هیچ‌وقت داخل GitHub یا برنامه ننویسید.

## ۲) GitHub و Render
فایل‌ها را (بعد از خارج کردن از zip) در GitHub بگذارید و در Render سرویس وصل به همان مخزن بسازید.
در Environment این‌ها را وارد کنید:

    SUPABASE_URL        = آدرس پروژه
    SUPABASE_KEY        = کلید service_role
    MITRA_BOT_TOKEN     = توکن ربات تلگرام
    MITRA_OWNER_IDS     = آیدی عددی شما (در ربات /id بزنید)

## ۳) ساخت APK
GitHub: Actions → APK → Run workflow، و آدرس Render (مثل `https://name.onrender.com`) را در `server_url` بنویسید.
تغییر آیکون فقط در همین APK کار می‌کند.

## تماس
تماس و لایو با سرور STUN رایگان کار می‌کنند. روی بعضی اینترنت‌های همراه یا VPN به سرور TURN نیاز است؛
در Render این سه متغیر را بگذارید: MITRA_TURN_URL ، MITRA_TURN_USER ، MITRA_TURN_PASS

## اشتراک‌ها
در ربات: /start → «💰 قیمت اشتراک‌ها» → طرح را بزنید → قیمت جدید (عدد تنها یعنی هزار تومان).
شماره کارت را هم از «💳 اطلاعات کارت» ثبت کنید.

---

# روش دیگر: نصب روی سرور گوگل

## ۱) ساخت سرور (Google Cloud → Compute Engine → Create instance)
- Machine type: `e2-micro`
- Region: `us-central1` یا `us-west1` یا `us-east1`
- Boot disk: **Ubuntu 24.04 LTS**، نوع Standard، حجم ۳۰ گیگابایت
- Firewall: هر دو گزینهٔ **Allow HTTP** و **Allow HTTPS** را روشن کنید
- بهتر است IP سرور را ثابت (Static) کنید؛ اگر IP عوض شود آدرس برنامه هم عوض می‌شود.

## ۲) نصب
در صفحهٔ سرور دکمهٔ **SSH** را بزنید، با Upload file همین فایل zip را بفرستید و اجرا کنید:

    sudo apt-get update && sudo apt-get install -y unzip
    unzip MITRA-google.zip -d mitra
    sudo bash mitra/deploy/setup-google-vm.sh

در پایان آدرس برنامه چاپ می‌شود، مثل `https://34.1.2.3.sslip.io/`.
اگر دامنه دارید: `sudo bash mitra/deploy/setup-google-vm.sh example.com`

## ۳) ساخت APK
در GitHub: Actions → APK → Run workflow و آدرس بالا را در `server_url` بنویسید.
APK بدون آدرس، آفلاین است و پیام به گوشی دیگر نمی‌رود.

## ربات تلگرام (اختیاری)
    sudo nano /etc/mitra.env      # MITRA_BOT_TOKEN و MITRA_OWNER_IDS
    sudo systemctl restart mitra

## نگهداری
- اطلاعات کاربران و فایل‌ها: `/var/lib/mitra` (از آن پشتیبان بگیرید)
- گزارش خطا: `sudo journalctl -u mitra -n 50`
- حجم هر فایل بین دو گوشی حداکثر ۸ مگابایت است.
