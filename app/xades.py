"""
Firma XAdES-BES para comprobantes electronicos del SRI de Ecuador.

Estructura compatible con la ficha tecnica del SRI / XAdES-BES (ETSI TS 101 903):
- ds:SignedInfo con 3 referencias: SignedProperties, KeyInfo (#Certificate) y
  el comprobante (#comprobante).
- Canonicalizacion exclusiva (exc-c14n) y RSA-SHA1 / SHA1.
- ds:KeyInfo con Id="Certificate", X509Certificate y RSAKeyValue.
- ds:Object / etsi:QualifyingProperties / etsi:SignedProperties con
  SigningTime, SigningCertificate (CertDigest + IssuerSerial) y DataObjectFormat.

Se implementa con lxml + cryptography para no depender de signxml (que ya no
permite SHA1).
"""
import base64
import hashlib
import re
import secrets
from datetime import datetime, timezone

from lxml import etree
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

DS_NS = "http://www.w3.org/2000/09/xmldsig#"
ETSI_NS = "http://uri.etsi.org/01903/v1.3.2#"
EXC_C14N = "http://www.w3.org/2001/10/xml-exc-c14n#"
XML_NS_ATTRS = f'xmlns:ds="{DS_NS}" xmlns:etsi="{ETSI_NS}"'
MAX_LINE = 76


class FirmaError(Exception):
    pass


def _b64(data):
    return base64.b64encode(data).decode("ascii")


def _sha1_b64(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return _b64(hashlib.sha1(data).digest())


def _wrap(texto, n=MAX_LINE):
    return "\n".join(texto[i:i + n] for i in range(0, len(texto), n))


def _canon_exc(xml_texto):
    if isinstance(xml_texto, bytes):
        datos = xml_texto
    else:
        limpio = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", xml_texto)
        datos = limpio.encode("utf-8")
    parsed = etree.fromstring(datos)
    return etree.tostring(parsed, method="c14n", exclusive=True, with_comments=False).decode("utf-8")


def _wrap_b64_der(cert):
    der_b64 = _b64(cert.public_bytes(serialization.Encoding.DER))
    return _wrap(der_b64)


def _modulus(key):
    n = key.public_key().public_numbers().n
    hex_n = format(n, "X")
    if len(hex_n) % 2:
        hex_n = "0" + hex_n
    return _wrap(_b64(bytes.fromhex(hex_n)))


def _exponent(key):
    e = key.public_key().public_numbers().e
    hex_e = format(e, "X")
    if len(hex_e) % 2:
        hex_e = "0" + hex_e
    return _b64(bytes.fromhex(hex_e))


def _issuer_name(cert):
    vals = {}
    for rdn in cert.issuer.rdns:
        for attr in rdn:
            oid = attr.oid
            value = str(attr.value).replace(",", "\\,")
            if oid == NameOID.COUNTRY_NAME:
                vals["C"] = value
            elif oid == NameOID.ORGANIZATION_NAME:
                vals["O"] = value
            elif oid == NameOID.ORGANIZATIONAL_UNIT_NAME:
                vals["OU"] = value
            elif oid == NameOID.COMMON_NAME:
                vals["CN"] = value
    return ",".join(f"{k}={vals[k]}" for k in ("C", "O", "OU", "CN") if k in vals)


def _signed_properties(cert_digest, serial_number, ref_id, issuer_name):
    signing_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        f'<etsi:SignedProperties {XML_NS_ATTRS} Id="SignedProperties">'
        "<etsi:SignedSignatureProperties>"
        f"<etsi:SigningTime>{signing_time}</etsi:SigningTime>"
        "<etsi:SigningCertificate>"
        "<etsi:Cert>"
        "<etsi:CertDigest>"
        f'<ds:DigestMethod Algorithm="{DS_NS}sha1"/>'
        f"<ds:DigestValue>{cert_digest}</ds:DigestValue>"
        "</etsi:CertDigest>"
        "<etsi:IssuerSerial>"
        f"<ds:X509IssuerName>{issuer_name}</ds:X509IssuerName>"
        f"<ds:X509SerialNumber>{serial_number}</ds:X509SerialNumber>"
        "</etsi:IssuerSerial>"
        "</etsi:Cert>"
        "</etsi:SigningCertificate>"
        "</etsi:SignedSignatureProperties>"
        "<etsi:SignedDataObjectProperties>"
        f'<etsi:DataObjectFormat ObjectReference="#Reference-ID-{ref_id}">'
        "<etsi:Description>contenido comprobante</etsi:Description>"
        "<etsi:MimeType>text/xml</etsi:MimeType>"
        "</etsi:DataObjectFormat>"
        "</etsi:SignedDataObjectProperties>"
        "</etsi:SignedProperties>"
    )


def _key_info(cert_b64, modulus, exponent):
    return (
        f'<ds:KeyInfo {XML_NS_ATTRS} Id="Certificate">'
        "<ds:X509Data>"
        f"<ds:X509Certificate>{cert_b64}</ds:X509Certificate>"
        "</ds:X509Data>"
        "<ds:KeyValue>"
        "<ds:RSAKeyValue>"
        f"<ds:Modulus>{modulus}</ds:Modulus>"
        f"<ds:Exponent>{exponent}</ds:Exponent>"
        "</ds:RSAKeyValue>"
        "</ds:KeyValue>"
        "</ds:KeyInfo>"
    )


def _signed_info(si_id, ref_id, digest_sp, digest_ki, digest_doc):
    return (
        f'<ds:SignedInfo {XML_NS_ATTRS} Id="Signature-SignedInfo{si_id}">'
        f'<ds:CanonicalizationMethod Algorithm="{EXC_C14N}"/>'
        f'<ds:SignatureMethod Algorithm="{DS_NS}rsa-sha1"/>'
        # 1) SignedProperties
        f'<ds:Reference Id="SignedPropertiesID{si_id}" '
        'Type="http://uri.etsi.org/01903#SignedProperties" URI="#SignedProperties">'
        "<ds:Transforms>"
        f'<ds:Transform Algorithm="{EXC_C14N}"/>'
        "</ds:Transforms>"
        f'<ds:DigestMethod Algorithm="{DS_NS}sha1"/>'
        f"<ds:DigestValue>{digest_sp}</ds:DigestValue>"
        "</ds:Reference>"
        # 2) KeyInfo (#Certificate)
        '<ds:Reference URI="#Certificate">'
        "<ds:Transforms>"
        f'<ds:Transform Algorithm="{EXC_C14N}"/>'
        "</ds:Transforms>"
        f'<ds:DigestMethod Algorithm="{DS_NS}sha1"/>'
        f"<ds:DigestValue>{digest_ki}</ds:DigestValue>"
        "</ds:Reference>"
        # 3) Comprobante (documento)
        f'<ds:Reference Id="Reference-ID-{ref_id}" URI="#comprobante">'
        "<ds:Transforms>"
        f'<ds:Transform Algorithm="{DS_NS}enveloped-signature"/>'
        f'<ds:Transform Algorithm="{EXC_C14N}"/>'
        "</ds:Transforms>"
        f'<ds:DigestMethod Algorithm="{DS_NS}sha1"/>'
        f"<ds:DigestValue>{digest_doc}</ds:DigestValue>"
        "</ds:Reference>"
        "</ds:SignedInfo>"
    )


def firmar_xml_xades(xml_texto, p12_bytes, password):
    """Devuelve el XML firmado con XAdES-BES (string con declaracion XML)."""
    if isinstance(xml_texto, bytes):
        xml_texto = xml_texto.decode("utf-8")
    if isinstance(password, str):
        password = password.encode("utf-8")

    try:
        key, cert, _extras = pkcs12.load_key_and_certificates(p12_bytes, password)
    except Exception as exc:  # noqa: BLE001
        raise FirmaError(f"Invalid password or PKCS12 data: {exc}") from exc
    if key is None or cert is None:
        raise FirmaError("El archivo .p12 no contiene clave privada y certificado.")
    if not isinstance(key, rsa.RSAPrivateKey):
        raise FirmaError("El certificado no usa una clave RSA (RSA-SHA1 requerido por el SRI).")

    # 1) Hash del comprobante (root id="comprobante") con exc-c14n
    digest_doc = _sha1_b64(_canon_exc(xml_texto).encode("utf-8"))

    cert_der = cert.public_bytes(serialization.Encoding.DER)
    cert_b64 = _wrap_b64_der(cert)
    cert_digest = _sha1_b64(cert_der)
    serial_number = cert.serial_number
    issuer_name = _issuer_name(cert)

    # 2) IDs dinamicos
    sig_id = secrets.randbelow(900000) + 100000
    si_id = secrets.randbelow(900000) + 100000
    ref_id = secrets.randbelow(900000) + 100000
    obj_id = secrets.randbelow(900000) + 100000

    signed_props = _signed_properties(cert_digest, serial_number, ref_id, issuer_name)
    digest_sp = _sha1_b64(_canon_exc(signed_props).encode("utf-8"))

    key_info = _key_info(cert_b64, _modulus(key), _exponent(key))
    digest_ki = _sha1_b64(_canon_exc(key_info).encode("utf-8"))

    signed_info = _signed_info(si_id, ref_id, digest_sp, digest_ki, digest_doc)
    signed_info_c14n = _canon_exc(signed_info)

    firma = key.sign(signed_info_c14n.encode("utf-8"), padding.PKCS1v15(), hashes.SHA1())
    firma_b64 = _wrap(_b64(firma))

    signature_fragment = (
        f'<ds:Signature {XML_NS_ATTRS} Id="Signature{sig_id}">'
        f"{signed_info}"
        f"<ds:SignatureValue>{firma_b64}</ds:SignatureValue>"
        f"{key_info}"
        f'<ds:Object Id="Signature{sig_id}-Object{obj_id}">'
        f'<etsi:QualifyingProperties Target="#Signature{sig_id}">'
        f"{signed_props}"
        "</etsi:QualifyingProperties>"
        "</ds:Object>"
        "</ds:Signature>"
    )

    # 3) Insertar la firma al final del documento, conservando la declaracion XML
    decl_match = re.match(r"^\s*(<\?xml[^>]*\?>)\s*", xml_texto)
    declaracion = decl_match.group(1) if decl_match else None
    root = etree.fromstring(xml_texto.encode("utf-8"))
    sig_el = etree.fromstring(signature_fragment.encode("utf-8"))
    root.append(sig_el)
    serializado = etree.tostring(root, encoding="utf-8", xml_declaration=False).decode("utf-8")
    if declaracion:
        return f'{declaracion}\n{serializado}'
    return serializado
