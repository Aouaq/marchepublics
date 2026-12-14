(() => {
    "use strict";

    const showBanner = (message, category = "danger") => {
        const main = document.querySelector(".app-main");
        if (!main) {
            return;
        }
        let stack = main.querySelector(".flash-stack");
        if (!stack) {
            stack = document.createElement("div");
            stack.className = "flash-stack mt-3";
            main.prepend(stack);
        }
        const alert = document.createElement("div");
        alert.className = `alert alert-${category} alert-dismissible fade show shadow-sm`;
        alert.setAttribute("role", "alert");
        alert.append(document.createTextNode(message));

        const close = document.createElement("button");
        close.type = "button";
        close.className = "btn-close";
        close.setAttribute("data-bs-dismiss", "alert");
        close.setAttribute("aria-label", "Fermer");
        alert.append(close);
        stack.append(alert);
    };

    document.addEventListener(
        "submit",
        (event) => {
            const form = event.target;
            if (!(form instanceof HTMLFormElement)) {
                return;
            }
            const message = form.getAttribute("data-confirm");
            if (message && !window.confirm(message)) {
                event.preventDefault();
                event.stopImmediatePropagation();
            }
        },
        true
    );

    document.addEventListener("click", (event) => {
        const back = event.target.closest("[data-back]");
        if (back) {
            event.preventDefault();
            if (window.history.length > 1) {
                window.history.back();
            } else {
                window.location.href = back.getAttribute("href") || "/";
            }
            return;
        }

        const toggle = event.target.closest("[data-toggle-password]");
        if (toggle) {
            const selector = toggle.getAttribute("data-toggle-password");
            const input = selector ? document.querySelector(selector) : null;
            if (input) {
                const showing = input.getAttribute("type") === "text";
                input.setAttribute("type", showing ? "password" : "text");
                const icon = toggle.querySelector("i");
                if (icon) {
                    icon.className = showing ? "bi bi-eye" : "bi bi-eye-slash";
                }
            }
        }
    });

    const initTooltips = (root = document) => {
        if (!window.bootstrap || !window.bootstrap.Tooltip) {
            return;
        }
        root.querySelectorAll('[data-bs-toggle="tooltip"]').forEach((element) => {
            if (!window.bootstrap.Tooltip.getInstance(element)) {
                new window.bootstrap.Tooltip(element);
            }
        });
    };

    const autoDismiss = (root = document) => {
        if (!window.bootstrap || !window.bootstrap.Alert) {
            return;
        }
        root.querySelectorAll(".flash-stack .alert").forEach((element) => {
            if (element.dataset.persistent === "true") {
                return;
            }
            window.setTimeout(() => {
                if (window.bootstrap.Alert.getInstance(element)) {
                    return;
                }
                window.bootstrap.Alert.getOrCreateInstance(element).close();
            }, 8000);
        });
    };

    document.addEventListener("DOMContentLoaded", () => {
        initTooltips();
        autoDismiss();
    });

    document.addEventListener("htmx:afterSwap", (event) => {
        initTooltips(event.target);
        autoDismiss(event.target);
    });

    document.addEventListener("htmx:responseError", (event) => {
        const status = event.detail && event.detail.xhr ? event.detail.xhr.status : 0;
        if (status === 401 || status === 403) {
            return;
        }
        showBanner(
            "La requête n'a pas pu aboutir. Rechargez la page et réessayez.",
            "danger"
        );
    });

    document.addEventListener("htmx:sendError", () => {
        showBanner("Connexion au serveur impossible. Vérifiez votre réseau.", "danger");
    });
})();
