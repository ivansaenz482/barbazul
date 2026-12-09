# Guía de conexión con el SRI

Empresa configurada: **SALINAS ESCOBAR IRMA LILIANA** — RUC **1803620234001**

Esta guía usa el módulo SRI que ya existe en el sistema. No hay que instalar
otro programa: todo se configura desde **SRI → Configuración**.

---

## 1. Lo que necesitas tener a mano

Antes de empezar, confirma con tu contador o en el portal del SRI:

- [ ] RUC activo y habilitado para **facturación electrónica**.
- [ ] **Certificado de firma electrónica** vigente (archivo `.p12` o `.pfx`) y su contraseña.
      Lo entrega el Banco Central, Security Data, u otra entidad autorizada.
- [ ] **Régimen tributario**: General, RIMPE Emprendedor o RIMPE Negocio Popular.
- [ ] Si eres **obligado a llevar contabilidad** (esto lo define el SRI según tus ingresos).
- [ ] **Dirección matriz** y datos del establecimiento (dirección, teléfono, email).
- [ ] **Establecimiento** y **punto de emisión** habilitados (normalmente `001` y `001`).

> El certificado vence. Anota su fecha de caducidad y renuévalo antes.

---

## 2. Datos de la empresa (ya actualizados)

Estos datos ya quedaron cargados en el sistema:

| Campo | Valor |
|---|---|
| Razón social | SALINAS ESCOBAR IRMA LILIANA |
| Nombre comercial | E&S MOTOR PART'S |
| RUC | 1803620234001 |
| Dirección | CCOP. FICOA DE MONTALVO SOLAR 3 Y SN, PASCUALES, GUAYAQUIL, GUAYAS |
| Teléfono | 0999465162 |
| Establecimiento | 001 |
| Punto de emisión | 001 |
| Ambiente | 1 — Pruebas |

Puedes verificarlos en:

- **Configuración → Datos de la empresa** (solo lectura, muestra lo que saldrá impreso).
- **SRI → Configuración** (aquí se editan).

Reemplaza la dirección y el teléfono si la empresa tiene otros datos fiscales.

---

## 3. Configurar el emisor en el sistema

1. Entra como usuario **administrador**.
2. Ve a **SRI → Configuración**.
3. Revisa y completa:

   | Campo | Qué poner |
   |---|---|
   | RUC | `1803620234001` |
   | Razón social | `SALINAS ESCOBAR IRMA LILIANA` |
   | Nombre comercial | `E&S MOTOR PART'S` |
   | Dirección matriz | `CCOP. FICOA DE MONTALVO SOLAR 3 Y SN, PASCUALES, GUAYAQUIL, GUAYAS` |
   | Establecimiento | `001` |
   | Punto de emisión | `001` |
   | Teléfono / Email | Datos de contacto de la empresa |
   | Régimen | El que consta en tu RUC |
   | % IVA | `15` (Ecuador, vigente) |
   | Ambiente | `1 — Pruebas` para empezar |
   | Obligado a llevar contabilidad | Según tu situación en el SRI |

4. En **Certificado digital**, sube el archivo `.p12` o `.pfx` y escribe su contraseña.
5. Pulsa **Guardar configuración**.

Si el certificado se cargó bien, verás el mensaje verde **“Certificado cargado”**.

> La contraseña del certificado se guarda en la base de datos. No compartas el
> acceso de administrador y cambia la contraseña del certificado si sospechas
> que se filtró.

---

## 4. Probar en ambiente de PRUEBAS (obligatorio antes de producir)

1. Crea una **factura de prueba** en el sistema (no una nota de venta).
   Usa un cliente con cédula/RUC válido o “Consumidor Final”.
2. Ve a **SRI → Facturas**.
3. En la factura de prueba pulsa **XML**. Se descarga el comprobante; si el
   certificado está bien cargado, saldrá **firmado**.
4. Pulsa **Enviar al SRI**.
   - Si el SRI la recibe y autoriza, la factura queda en estado **Autorizada**.
   - Si la devuelve, el sistema muestra el detalle del error.
5. Valida la factura en el portal del SRI:
   **https://www.sri.gob.ec → Consultas y servicios en línea → Comprobantes electrónicos → Consulta de comprobantes**.
   Pega la **clave de acceso** de 49 dígitos que aparece en el RIDE/XML.

Repite hasta que una factura de prueba quede autorizada.

### Errores frecuentes en pruebas

| Mensaje / síntoma | Causa probable |
|---|---|
| “No hay certificado cargado” | El `.p12` no se subió o la ruta se perdió al redeploy. |
| “No se pudo leer la clave/certificado” | Contraseña incorrecta o archivo dañado. |
| “FIRMA INVÁLIDA” | Certificado vencido o no emitido para firma electrónica. |
| “RUC no autorizado” | RUC no habilitado para facturación electrónica. |
| “SECUENCIAL” / “clave de acceso” | Secuencial repetido o fuera de orden. |
| “IDENTIFICACIÓN DEL COMPRADOR” | Cédula/RUC del cliente mal escrito. |
| “OBLIGADO A LLEVAR CONTABILIDAD” | El check no coincide con tu situación en el SRI. |

---

## 5. Pasar a PRODUCCIÓN

Cuando una factura de prueba ya esté **autorizada** en el SRI:

1. Ve a **SRI → Configuración**.
2. Cambia **Ambiente** de `1 — Pruebas` a `2 — Producción`.
3. Guarda.
4. Emite la primera factura real.
5. Pulsa **Enviar al SRI** y verifica que quede **Autorizada**.
6. Imprime el **RIDE** desde el sistema y entrégalo al cliente.

> No cambies a producción hasta tener el certificado definitivo y el RUC
> habilitado. Las facturas de prueba no tienen validez tributaria.

---

## 6. Puntos importantes para producción

- **Secuencial de facturas:** el sistema usa el número interno de venta como
  secuencial. Si en el mismo local también emites notas de venta, pueden quedar
  números saltados. El SRI exige que el secuencial de facturas sea consecutivo;
  si te rechaza por secuencial, avísame para implementar una numeración
  exclusiva por establecimiento/punto de emisión.
- **Certificado en la nube:** en Railway el archivo subido se guarda en el
  disco del contenedor. Si el servicio se reconstruye sin volumen persistente,
  hay que volver a subir el `.p12`. Conviene montar un volumen persistente para
  `uploads/sri`.
- **Respaldos:** guarda una copia del `.p12` y su contraseña en un lugar seguro,
  fuera del servidor.
- **Contraseña del certificado:** si cambias la contraseña del `.p12`, vuelve a
  subirlo y actualiza la clave en el sistema.
- **Notas de crédito y retenciones:** el módulo ya genera XML para estos
  comprobantes, pero cada uno debe probarse por separado antes de usarlo en
  producción.
- **ATS y declaraciones:** revisa los valores con tu contador; el sistema
  calcula IVA al 15 % y asume que los precios de venta **incluyen IVA**.

---

## 7. Checklist final

- [ ] Datos de la empresa correctos (razón social y RUC).
- [ ] Certificado `.p12` vigente y cargado.
- [ ] Contraseña del certificado correcta.
- [ ] Régimen, obligado a contabilidad e IVA configurados.
- [ ] Factura de prueba autorizada en ambiente 1.
- [ ] Ambiente cambiado a 2 — Producción.
- [ ] Primera factura real autorizada.
- [ ] RIDE impreso y entregado.
- [ ] Respaldo del certificado guardado fuera del servidor.
