/* Pop-ups must sit directly in <body>: inside the page layout they can end up underneath Bootstrap's dim backdrop
 * (the page looks blurred and nothing can be clicked). Moves a modal there just before it opens, unless it is inside
 * a <form> (moving it would take its fields out of the form). */
(function () {
    "use strict";
    document.addEventListener("show.bs.modal", function (event) {
        var modal = event.target;
        if (!modal || !modal.classList || !modal.classList.contains("modal")) return;
        if (modal.parentElement === document.body || modal.closest("form")) return;
        document.body.appendChild(modal);
    }, true);
})();
