/* NovaSysT Panel Maestro — Interacciones de interfaz */
(function () {
  'use strict';

  const $ = (sel, ctx) => (ctx || document).querySelector(sel);
  const $$ = (sel, ctx) => Array.from((ctx || document).querySelectorAll(sel));

  /* ------------------------------------------------------------------
     Sidebar movil
     ------------------------------------------------------------------ */
  const sidebar = $('#sidebar');
  const backdrop = $('#sidebarBackdrop');
  const menuBtn = $('#menuBtn');

  function cerrarSidebar() {
    if (!sidebar) return;
    sidebar.classList.remove('open');
    if (backdrop) backdrop.classList.remove('show');
  }

  if (menuBtn && sidebar) {
    menuBtn.addEventListener('click', () => {
      const abierto = sidebar.classList.toggle('open');
      if (backdrop) backdrop.classList.toggle('show', abierto);
    });
  }
  if (backdrop) backdrop.addEventListener('click', cerrarSidebar);
  $$('.sidebar .nav-link').forEach((a) => a.addEventListener('click', cerrarSidebar));

  /* ------------------------------------------------------------------
     Cerrar alertas / auto ocultar
     ------------------------------------------------------------------ */
  $$('.alert-close').forEach((btn) => {
    btn.addEventListener('click', () => {
      const alerta = btn.closest('.alert');
      if (alerta) alerta.remove();
    });
  });
  $$('.flashes .alert').forEach((alerta) => {
    setTimeout(() => {
      alerta.classList.add('alert-hide');
      setTimeout(() => alerta.remove(), 380);
    }, 9000);
  });

  /* ------------------------------------------------------------------
     Mostrar / ocultar contrasena en login
     ------------------------------------------------------------------ */
  $$('[data-toggle-password]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const input = $(btn.getAttribute('data-toggle-password'));
      if (!input) return;
      input.type = input.type === 'password' ? 'text' : 'password';
      input.focus();
    });
  });

  /* ------------------------------------------------------------------
     Copiar al portapapeles
     ------------------------------------------------------------------ */
  let toastTimer = null;
  function toast(mensaje) {
    let el = $('#panelToast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'panelToast';
      el.className = 'toast';
      document.body.appendChild(el);
    }
    el.textContent = mensaje;
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 2200);
  }

  async function copiar(texto) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(texto);
      } else {
        const ta = document.createElement('textarea');
        ta.value = texto;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
      }
      toast('Copiado al portapapeles');
    } catch (e) {
      toast('No se pudo copiar');
    }
  }

  $$('[data-copy]').forEach((btn) => {
    btn.addEventListener('click', () => copiar(btn.getAttribute('data-copy') || ''));
  });

  /* ------------------------------------------------------------------
     Revelar / ocultar token
     ------------------------------------------------------------------ */
  [['#tokenTexto', '#tokenReveal'], ['#controlTokenTexto', '#controlTokenReveal']].forEach(([textoSel, botonSel]) => {
    const tokenTexto = $(textoSel);
    const tokenReveal = $(botonSel);
    if (!tokenTexto || !tokenReveal) return;
    tokenReveal.addEventListener('click', () => {
      const visible = tokenTexto.getAttribute('data-visible') === '1';
      tokenTexto.textContent = visible ? '••••••••••••••••' : tokenTexto.getAttribute('data-secret');
      tokenTexto.setAttribute('data-visible', visible ? '0' : '1');
    });
  });

  /* ------------------------------------------------------------------
     Confirmacion antes de enviar formularios
     ------------------------------------------------------------------ */
  $$('form[data-confirm]').forEach((form) => {
    form.addEventListener('submit', (ev) => {
      if (!window.confirm(form.getAttribute('data-confirm'))) ev.preventDefault();
    });
  });

  /* ------------------------------------------------------------------
     Formulario de cliente: sugerir precio al cambiar de plan
     ------------------------------------------------------------------ */
  const planSelect = $('#planSelect');
  const precioInput = $('#precio');
  if (planSelect && precioInput) {
    planSelect.addEventListener('change', () => {
      const opcion = planSelect.options[planSelect.selectedIndex];
      const sugerido = opcion ? opcion.getAttribute('data-precio') : null;
      if (!sugerido) return;
      const actual = (precioInput.value || '').trim();
      if (!actual || actual === '32' || actual === '32.00' || actual === '335' || actual === '335.00') {
        precioInput.value = Number(sugerido).toFixed(2);
      }
    });
  }

  /* ------------------------------------------------------------------
     Graficas del dashboard
     ------------------------------------------------------------------ */
  const charts = window.PANEL_CHARTS;
  if (charts && window.Chart) {
    Chart.defaults.font.family = "'Inter', system-ui, sans-serif";
    Chart.defaults.color = '#64748b';

    const canvasIngresos = $('#ingresosChart');
    if (canvasIngresos) {
      const ctx = canvasIngresos.getContext('2d');
      const grad = ctx.createLinearGradient(0, 0, 0, 280);
      grad.addColorStop(0, 'rgba(20, 145, 155, 0.26)');
      grad.addColorStop(1, 'rgba(20, 145, 155, 0.0)');
      new Chart(ctx, {
        type: 'line',
        data: {
          labels: charts.labels || [],
          datasets: [{
            label: 'Ingresos',
            data: charts.ingresos || [],
            borderColor: '#0e7490',
            backgroundColor: grad,
            borderWidth: 2.5,
            pointBackgroundColor: '#fff',
            pointBorderColor: '#0e7490',
            pointBorderWidth: 2,
            pointRadius: 4,
            pointHoverRadius: 6,
            tension: 0.38,
            fill: true,
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          interaction: { intersect: false, mode: 'index' },
          plugins: {
            legend: { display: false },
            tooltip: {
              backgroundColor: '#0a2434',
              padding: 11,
              cornerRadius: 9,
              displayColors: false,
              titleFont: { weight: '600' },
              callbacks: {
                label: (c) => ' $' + Number(c.parsed.y || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
              },
            },
          },
          scales: {
            x: {
              grid: { display: false },
              border: { display: false },
              ticks: { font: { size: 11.5, weight: '600' } },
            },
            y: {
              beginAtZero: true,
              grid: { color: '#eef2f7', drawTicks: false },
              border: { display: false },
              ticks: {
                font: { size: 11.5 },
                padding: 8,
                callback: (v) => '$' + Number(v).toLocaleString('en-US'),
              },
            },
          },
        },
      });
    }

    const canvasPlanes = $('#planesChart');
    if (canvasPlanes) {
      new Chart(canvasPlanes.getContext('2d'), {
        type: 'doughnut',
        data: {
          labels: ['Mensual', 'Anual', 'Personalizado'],
          datasets: [{
            data: [charts.planes.mensual || 0, charts.planes.anual || 0, charts.planes.personalizado || 0],
            backgroundColor: ['#0e7490', '#3b82f6', '#8b5cf6'],
            borderColor: '#ffffff',
            borderWidth: 3,
            hoverOffset: 6,
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          cutout: '68%',
          plugins: {
            legend: { display: false },
            tooltip: {
              backgroundColor: '#0a2434',
              padding: 10,
              cornerRadius: 9,
            },
          },
        },
      });
    }
  }
})();
