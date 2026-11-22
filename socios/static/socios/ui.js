/* Comportamientos compartidos por las tres plantillas base. */
(function () {
    var main = document.querySelector('main');
    if (main) {
        main.id = 'contenido-principal';
        main.tabIndex = -1;
        if (!document.querySelector('.skip-link')) {
            var salto = document.createElement('a');
            salto.href = '#contenido-principal';
            salto.className = 'skip-link';
            salto.textContent = 'Ir al contenido';
            document.body.prepend(salto);
        }
    }
    document.querySelectorAll('.nav-link.active').forEach(function (a) {
        a.setAttribute('aria-current', 'page');
    });
    document.querySelectorAll('.offcanvas').forEach(function (menu) {
        var cabecera = document.createElement('div');
        cabecera.className = 'offcanvas-header border-bottom';
        var titulo = document.createElement('h2');
        titulo.className = 'h6 mb-0';
        titulo.textContent = 'Menú principal';
        var cerrarMenu = document.createElement('button');
        cerrarMenu.type = 'button';
        cerrarMenu.className = 'btn-close';
        cerrarMenu.setAttribute('data-bs-dismiss', 'offcanvas');
        cerrarMenu.setAttribute('aria-label', 'Cerrar menú');
        cabecera.append(titulo, cerrarMenu);
        menu.prepend(cabecera);
    });
    /* Tablas → tarjetas en el celular: cada celda toma como etiqueta el título de su columna. */
    document.querySelectorAll('table.table-cards').forEach(function (tabla) {
        // Un título solo para lectores de pantalla (visually-hidden) cuenta como columna de acciones.
        var titulos = Array.prototype.map.call(tabla.querySelectorAll('thead th'), function (th) {
            var copia = th.cloneNode(true);
            copia.querySelectorAll('.visually-hidden').forEach(function (n) { n.remove(); });
            return copia.textContent.trim();
        });
        tabla.querySelectorAll('tbody tr').forEach(function (tr) {
            Array.prototype.forEach.call(tr.children, function (td, i) {
                if (!td.hasAttribute('data-label') && !td.hasAttribute('colspan')) td.setAttribute('data-label', titulos[i] || '');
                // El valor va en un contenedor propio para apilar varias líneas (correo + teléfono) sin desbordar.
                if (i > 0 && td.getAttribute('data-label') && !td.querySelector(':scope > .td-valor')) {
                    var valor = document.createElement('div');
                    valor.className = 'td-valor';
                    while (td.firstChild) valor.appendChild(td.firstChild);
                    td.appendChild(valor);
                }
                // Una celda sin nada que mostrar no ocupa una línea en la tarjeta.
                if (!td.textContent.trim() && !td.querySelector('img, svg, input, button, a, i')) td.classList.add('td-vacia');
            });
        });
    });

    /* Tabla de progreso: abre mostrando la medición más reciente (a la derecha), como al dar vuelta la hoja. */
    function hojaAlFinal() { document.querySelectorAll('.hoja').forEach(function (h) { h.scrollLeft = h.scrollWidth; }); }
    hojaAlFinal();
    window.addEventListener('load', hojaAlFinal);  // de nuevo cuando ya cargaron las fuentes

    /* Bottom sheets: <dialog class="sheet" id="x"> + botón data-sheet-abrir="x".
       Se cierran tocando afuera, con Esc, con [data-sheet-cerrar] o arrastrando la manilla hacia abajo. */
    function abrir(sheet) { if (typeof sheet.showModal === 'function') sheet.showModal(); else sheet.setAttribute('open', ''); }
    function cerrar(sheet) { if (typeof sheet.close === 'function') sheet.close(); else sheet.removeAttribute('open'); }
    window.sheetAbrir = abrir;
    window.sheetCerrar = cerrar;
    document.querySelectorAll('[data-sheet-abrir]').forEach(function (b) {
        b.addEventListener('click', function () {
            var sheet = document.getElementById(b.dataset.sheetAbrir);
            if (sheet) abrir(sheet);
        });
    });
    document.querySelectorAll('dialog.sheet').forEach(function (sheet) {
        if (sheet.dataset.sheetListo) return;
        sheet.dataset.sheetListo = '1';
        sheet.addEventListener('click', function (e) { if (e.target === sheet) cerrar(sheet); });
        sheet.querySelectorAll('[data-sheet-cerrar]').forEach(function (b) { b.addEventListener('click', function () { cerrar(sheet); }); });
        var handle = sheet.querySelector('.sheet-handle'), box = sheet.querySelector('.sheet-box'), y0 = null;
        if (!handle || !box) return;
        handle.addEventListener('pointerdown', function (e) { y0 = e.clientY; handle.setPointerCapture(e.pointerId); box.style.transition = 'none'; });
        handle.addEventListener('pointermove', function (e) { if (y0 !== null) box.style.transform = 'translateY(' + Math.max(0, e.clientY - y0) + 'px)'; });
        handle.addEventListener('pointerup', function (e) {
            var dy = y0 === null ? 0 : e.clientY - y0;
            y0 = null;
            box.style.transition = 'transform .2s ease';
            box.style.transform = '';
            if (dy > 80) cerrar(sheet);
        });
    });

    /* Indicar la navegación conservando el contenido y el foco de la página actual. */
    document.addEventListener('click', function (e) {
        var a = e.target.closest('a[data-skeleton], .sidebar a.nav-link, .offcanvas a.nav-link');
        if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || a.target === '_blank') return;
        var href = a.getAttribute('href') || '';
        if (!href || href.charAt(0) === '#' || a.hasAttribute('download')) return;
        var url = new URL(a.href, location.href);
        if (url.origin !== location.origin) return;
        if (url.pathname === location.pathname && url.search === location.search) {
            var menuActual = a.closest('.offcanvas');
            if (menuActual && window.bootstrap) {
                var instancia = bootstrap.Offcanvas.getInstance(menuActual);
                if (instancia) instancia.hide();
            }
            return;
        }
        var destino = document.querySelector(a.dataset.skeletonDestino || 'main');
        if (!destino) return;
        var menu = a.closest('.offcanvas');
        if (menu && window.bootstrap) { var oc = bootstrap.Offcanvas.getInstance(menu); if (oc) oc.hide(); }
        setTimeout(function () {
            if (document.querySelector('.navigation-progress')) return;
            var indicador = document.createElement('div');
            indicador.className = 'navigation-progress';
            indicador.setAttribute('role', 'status');
            indicador.setAttribute('aria-label', 'Abriendo página');
            document.body.append(indicador);
            setTimeout(function () { indicador.remove(); }, 10000);
        }, 150);
    });
    // Restaurar el indicador al volver desde otra página.
    window.addEventListener('pageshow', function (e) {
        document.querySelectorAll('.navigation-progress').forEach(function (n) { n.remove(); });
    });
})();
