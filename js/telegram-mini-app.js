(() => {
    const tg = window.Telegram?.WebApp;

    if (tg) {
        tg.ready();
        tg.expand();

        try {
            tg.setHeaderColor("#07111f");
            tg.setBackgroundColor("#07111f");
        } catch (_) {}
    }

    document.querySelectorAll("[data-action]").forEach((button) => {
        button.addEventListener("click", () => {
            const action = button.dataset.action;

            if (!action) return;

            if (tg && tg.initData) {
                tg.sendData(JSON.stringify({
                    action,
                    version: 1
                }));
                return;
            }

            const labels = {
                chat: "گفت‌وگو با هوش مصنوعی",
                account: "حساب کاربری",
                plans: "اشتراک‌ها",
                support: "پشتیبانی",
                help: "راهنما"
            };

            alert(
                "این پیش‌نمایش محلی است.\n" +
                "برای اجرای این گزینه داخل تلگرام، صفحه را از طریق HTTPS و Mini App باز کنید.\n\n" +
                (labels[action] || action)
            );
        });
    });
})();