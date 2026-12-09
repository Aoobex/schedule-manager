/* 侧边导航：当前项滑动指示器，鼠标/键盘切换时平滑移动 */
(function () {
    "use strict";

    var nav = document.getElementById("app-nav");
    var list = document.getElementById("app-nav-list");
    var slider = document.getElementById("app-nav-slider");
    if (!nav || !list || !slider) return;

    var items = Array.prototype.slice.call(list.querySelectorAll(".app-nav__item"));
    var active = list.querySelector('.app-nav__item[aria-current="page"]');
    var hovering = null;

    function isHorizontal() {
        return window.matchMedia("(max-width: 991.98px)").matches;
    }

    function place(target, animate) {
        if (!target) {
            slider.style.opacity = "0";
            return;
        }
        if (!animate) slider.classList.add("is-instant");

        var horizontal = isHorizontal();
        slider.style.width = (horizontal ? target.offsetWidth : list.clientWidth) + "px";
        slider.style.height = target.offsetHeight + "px";
        slider.style.transform = horizontal
            ? "translate(" + target.offsetLeft + "px," + target.offsetTop + "px)"
            : "translate(0px," + target.offsetTop + "px)";
        slider.style.opacity = "1";

        if (!animate) {
            void slider.offsetWidth;
            slider.classList.remove("is-instant");
        }
    }

    function current() {
        return hovering || active;
    }

    function refresh(animate) {
        place(current(), animate);
    }

    items.forEach(function (item) {
        item.addEventListener("mouseenter", function () {
            hovering = item;
            place(item, true);
        });
        item.addEventListener("focus", function () {
            place(item, true);
        });
    });

    list.addEventListener("mouseleave", function () {
        hovering = null;
        place(active, true);
    });

    list.addEventListener("focusout", function (event) {
        if (!list.contains(event.relatedTarget)) {
            place(active, true);
        }
    });

    window.addEventListener("resize", function () {
        refresh(false);
        centerActive();
    });

    function centerActive() {
        if (!isHorizontal() || !active) return;
        var target = active.offsetLeft - (list.clientWidth - active.offsetWidth) / 2;
        list.scrollTo({ left: Math.max(0, target), behavior: "smooth" });
    }

    function init() {
        // 首次定位不做动画，避免页面加载时指示器从左上角滑入
        place(active, false);
        centerActive();
        window.requestAnimationFrame(function () {
            slider.style.opacity = "1";
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();

/* 闲置超时提醒：超过服务端配置的闲置时长没有操作也没有刷新，就重载页面
   （重载会带上已过期的 Cookie，服务端会跳转到登录页）。 */
(function () {
    "use strict";

    if (!document.getElementById("app-nav")) return;

    var meta = document.querySelector('meta[name="idle-timeout"]');
    var seconds = parseInt(meta ? meta.content : "", 10);
    var limit = (seconds > 0 ? seconds : 3600) * 1000;
    var KEY = "schedule:last-active";
    var last = Date.now();

    try {
        var stored = Number(window.localStorage.getItem(KEY));
        if (stored > 0) last = stored;
    } catch (error) {}

    function touch() {
        last = Date.now();
        try {
            window.localStorage.setItem(KEY, String(last));
        } catch (error) {}
    }

    // 打开或刷新页面本身算一次活动，服务端也会因此续期
    touch();

    ["pointerdown", "keydown", "wheel", "touchstart", "scroll"].forEach(function (name) {
        window.addEventListener(name, touch, { passive: true });
    });

    // 多标签页共享活动时间：一个标签有操作，其它标签不判定为闲置
    window.addEventListener("storage", function (event) {
        if (event.key !== KEY) return;
        var value = Number(event.newValue);
        if (value > 0) last = value;
    });

    function check() {
        if (Date.now() - last >= limit) {
            window.location.reload();
        }
    }

    document.addEventListener("visibilitychange", function () {
        if (!document.hidden) check();
    });
    window.addEventListener("focus", check);
    window.setInterval(check, 30000);
})();
