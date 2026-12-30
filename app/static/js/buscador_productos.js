/*
 * Buscador de productos compartido (mismo concepto que Caja/Ventas):
 * - Consulta la API en vivo (sin cargar miles de productos en el HTML).
 * - Muestra nombre, marca/categoria, codigo/SKU y stock local/matriz/precios.
 * - El lector de codigo de barras funciona: al escanear y enviar Enter
 *   selecciona el codigo exacto (barcode/SKU/ID) o el primer resultado.
 *
 * Uso en plantillas:
 *   <select name="product_id[]" data-product-search data-api="..." data-contexto="venta">
 */
(function () {
    'use strict';

    function esc(v) {
        return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function money(n) { return '$' + (Number(n) || 0).toFixed(2); }
    function norm(v) { return String(v == null ? '' : v).trim().toLowerCase(); }

    function urlConParametros(api, params) {
        var qs = Object.keys(params).filter(function (k) { return params[k] !== '' && params[k] != null; })
            .map(function (k) { return encodeURIComponent(k) + '=' + encodeURIComponent(params[k]); }).join('&');
        return api + (api.indexOf('?') >= 0 ? '&' : '?') + qs;
    }

    function initProductSearch(select) {
        if (!select || select.dataset.psInit === '1') return;
        select.dataset.psInit = '1';

        var api = select.dataset.api || '/productos/api/buscar';
        var contexto = select.dataset.contexto || '';
        var placeholder = select.dataset.placeholder || 'Busca producto por nombre, código, SKU o marca...';
        var showCost = select.dataset.showCost === '1';
        var inactivos = select.dataset.inactivos === '1';
        var limite = select.dataset.limit || '150';

        var wrap = document.createElement('div');
        wrap.className = 'ps-wrap';
        select.parentNode.insertBefore(wrap, select);
        wrap.appendChild(select);
        select.style.display = 'none';
        select.tabIndex = -1;

        var group = document.createElement('div');
        group.className = 'ps-input-group';
        var input = document.createElement('input');
        input.type = 'text';
        input.className = 'form-control form-control-sm ps-input';
        input.placeholder = placeholder;
        input.autocomplete = 'off';
        input.setAttribute('aria-label', placeholder);
        var caret = document.createElement('i');
        caret.className = 'bi bi-search ps-caret';
        group.appendChild(input);
        group.appendChild(caret);

        var list = document.createElement('div');
        list.className = 'ps-list d-none';
        wrap.appendChild(group);
        wrap.appendChild(list);

        var items = [];
        var activo = -1;
        var timer = null;
        var seq = 0;

        function opcionSeleccionada() {
            var opt = select.options[select.selectedIndex];
            return (opt && opt.value) ? opt : null;
        }
        var inicial = opcionSeleccionada();
        if (inicial) input.value = inicial.textContent.trim();

        function cerrar() {
            list.classList.add('d-none');
            list.innerHTML = '';
            activo = -1;
        }

        function posicionar() {
            var r = input.getBoundingClientRect();
            list.style.left = Math.max(6, r.left) + 'px';
            list.style.width = Math.max(r.width, 280) + 'px';
            list.style.top = (r.bottom + 2) + 'px';
            // Si no cabe abajo, abrir hacia arriba
            var alto = list.offsetHeight || 0;
            if (alto && r.bottom + alto + 8 > window.innerHeight && r.top - alto - 2 > 4) {
                list.style.top = (r.top - alto - 2) + 'px';
            }
        }

        function pintar() {
            list.innerHTML = '';
            if (!items.length) {
                list.innerHTML = '<div class="ps-empty">Sin resultados. Escribe el código y pulsa Enter.</div>';
                list.classList.remove('d-none');
                posicionar();
                return;
            }
            items.forEach(function (p, i) {
                var el = document.createElement('div');
                el.className = 'ps-item' + (i === activo ? ' ps-active' : '');
                el.dataset.idx = String(i);
                var metaPartes = [p.brand || '', p.category || '', p.presentacion || ''].filter(Boolean);
                var codigos = [p.sku || '', p.barcode || ''].filter(Boolean);
                var html = '<div class="ps-name">' + esc(p.name || '') +
                    (p.active === false ? '<span class="ps-inactivo">archivado</span>' : '') + '</div>';
                if (metaPartes.length) html += '<div class="ps-meta">' + esc(metaPartes.join(' · ')) + '</div>';
                if (codigos.length) html += '<div class="ps-meta">Código: <span class="ps-code">' + esc(codigos.join(' / ')) + '</span></div>';
                var stockTxt = 'Stock L: ' + (Number(p.stock_local) || 0) + ' · M: ' + (Number(p.stock_matriz) || 0);
                var precioTxt = '';
                if (showCost && Number(p.cost_price) > 0) precioTxt += 'Costo: ' + money(p.cost_price) + ' · ';
                precioTxt += 'PVP1: ' + money(p.sale_price) + ' · PVP2: ' + money(p.price_mayorista) +
                    ' · Crédito: ' + money(p.price_credito);
                html += '<div class="ps-meta"><span>' + esc(stockTxt) + '</span> · <span class="ps-precio">' + esc(precioTxt) + '</span></div>';
                el.innerHTML = html;
                el.addEventListener('mousedown', function (ev) { ev.preventDefault(); });
                el.addEventListener('click', function () { elegir(p); });
                list.appendChild(el);
            });
            list.classList.remove('d-none');
            posicionar();
            var act = list.querySelector('.ps-item.ps-active');
            if (act && act.scrollIntoView) act.scrollIntoView({ block: 'nearest' });
        }

        function elegir(p) {
            if (!p) return;
            select.innerHTML = '';
            var ph = document.createElement('option'); ph.value = ''; ph.textContent = '';
            select.appendChild(ph);
            var opt = document.createElement('option');
            opt.value = String(p.product_id);
            opt.textContent = (p.name || '') + (p.sku ? ' (' + p.sku + ')' : '');
            // Datos para los manejadores existentes (precios, stock por bodega, costo, codigo)
            opt.setAttribute('data-price', p.sale_price != null ? p.sale_price : '');
            opt.setAttribute('data-price-contado', p.sale_price != null ? p.sale_price : '');
            opt.setAttribute('data-price-credito', p.price_credito || p.sale_price || '');
            opt.setAttribute('data-price-mayorista', p.price_mayorista || p.sale_price || '');
            opt.setAttribute('data-cost', p.cost_price != null ? p.cost_price : '');
            opt.setAttribute('data-codigo', p.sku || p.barcode || '');
            opt.setAttribute('data-stock-local', p.stock_local != null ? p.stock_local : '0');
            opt.setAttribute('data-stock-matriz', p.stock_matriz != null ? p.stock_matriz : '0');
            if (p.stock_por_ubicacion) {
                Object.keys(p.stock_por_ubicacion).forEach(function (clave) {
                    opt.setAttribute('data-stock-' + clave, p.stock_por_ubicacion[clave]);
                });
            }
            select.appendChild(opt);
            select.value = String(p.product_id);
            input.value = opt.textContent;
            cerrar();
            select.dispatchEvent(new Event('change', { bubbles: true }));
            wrap.dispatchEvent(new CustomEvent('producto-seleccionado', { bubbles: true, detail: p }));
        }

        function limpiarSeleccion() {
            if (select.value !== '') {
                select.innerHTML = '<option value=""></option>';
                select.value = '';
                select.dispatchEvent(new Event('change', { bubbles: true }));
            }
        }

        async function pedir(q) {
            var mySeq = ++seq;
            var params = { q: q || '', limit: limite };
            if (contexto) params.contexto = contexto;
            if (inactivos) params.inactivos = '1';
            try {
                var r = await fetch(urlConParametros(api, params), { headers: { 'Accept': 'application/json' } });
                if (!r.ok) throw new Error('HTTP ' + r.status);
                var data = await r.json();
                if (mySeq !== seq) return null;
                return data.items || [];
            } catch (err) {
                if (mySeq !== seq) return null;
                return [];
            }
        }

        async function buscar(q) {
            list.innerHTML = '<div class="ps-loading">Buscando...</div>';
            list.classList.remove('d-none');
            posicionar();
            var res = await pedir(q);
            if (res === null) return;
            items = res;
            activo = items.length ? 0 : -1;
            pintar();
        }

        async function seleccionarPorEnter(texto) {
            var res = await pedir(texto);
            if (res === null) return;
            items = res;
            if (!items.length) {
                activo = -1;
                pintar();
                return;
            }
            var term = norm(texto);
            var exacto = null;
            for (var i = 0; i < items.length; i++) {
                var p = items[i];
                if (norm(p.barcode) === term || norm(p.sku) === term ||
                    (/^\d+$/.test(term) && String(p.product_id) === term)) {
                    exacto = p; break;
                }
            }
            elegir(exacto || items[0]);
        }

        input.addEventListener('input', function () {
            limpiarSeleccion();
            // Invalida cualquier busqueda anterior (por ejemplo la del focus) y evita
            // seleccionar un resultado viejo si el lector escribe y envia Enter rapido.
            seq++;
            items = [];
            activo = -1;
            cerrar();
            clearTimeout(timer);
            var texto = input.value.trim();
            timer = setTimeout(function () { buscar(texto); }, 150);
        });

        input.addEventListener('focus', function () {
            clearTimeout(timer);
            buscar(input.value.trim());
        });

        input.addEventListener('keydown', function (e) {
            if (e.key === 'ArrowDown') {
                if (!items.length) return;
                e.preventDefault();
                activo = (activo + 1) % items.length;
                pintar();
            } else if (e.key === 'ArrowUp') {
                if (!items.length) return;
                e.preventDefault();
                activo = (activo - 1 + items.length) % items.length;
                pintar();
            } else if (e.key === 'Enter') {
                e.preventDefault();
                clearTimeout(timer);
                var texto = input.value.trim();
                if (!texto) return;
                // Si hay resultados visibles y el usuario movio la seleccion, respetar el activo;
                // si es escaneo rapido (sin lista visible), buscar y elegir el codigo exacto.
                if (!list.classList.contains('d-none') && activo >= 0 && items[activo]) {
                    elegir(items[activo]);
                } else {
                    seleccionarPorEnter(texto);
                }
            } else if (e.key === 'Escape') {
                cerrar();
            }
        });

        input.addEventListener('blur', function () {
            setTimeout(function () {
                if (!wrap.contains(document.activeElement)) cerrar();
            }, 180);
        });
        window.addEventListener('resize', function () { if (!list.classList.contains('d-none')) posicionar(); });
        window.addEventListener('scroll', function (e) {
            if (!list.classList.contains('d-none') && e.target !== list) posicionar();
        }, true);
    }

    window.initProductSearch = initProductSearch;

    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('select[data-product-search]').forEach(initProductSearch);
    });
})();
