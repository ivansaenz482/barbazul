from app.models.core import Role, User, Supplier, Category, Product, Customer, Branch, BranchStock, CompanySetting, Seller, CommissionPayment, MechanicPayment, SalesGoal
from app.models.sales import Sale, SaleDetail, Payment, InventoryMovement
from app.models.purchases import (PurchaseInvoice, PurchaseInvoiceDetail, SupplierPayment,
                                  SupplierOrder, SupplierOrderDetail)
from app.models.guides import DeliveryGuide, DeliveryGuideDetail
from app.models.dispatch import DispatchGuide, DispatchGuideDetail
from app.models.expenses import Employee, Expense, Attendance, LeaveRequest, Advance
from app.models.biometrico import BiometricDevice, EmployeeFingerprint
from app.models.sri import SriConfig, Retencion
from app.models.notas_credito import NotaCredito, NotaCreditoDetail
from app.models.audit import AuditLog
from app.models.push import PushSubscription
from app.models.correo import FacturaRecibida
from app.models.asistente import AsistenteConversacion, AsistenteConocimiento
from app.models.transfers import StockTransfer, StockTransferDetail
from app.models.cajas import CajaDia
from app.models.conteo import ConteoInventario, ConteoDetalle
from app.models.historial import (HistorialVenta, HistorialVentaDetalle, HistorialVentaPago,
                                  HistorialCompra, HistorialCompraDetalle, HistorialCompraPago,
                                  HistorialArticuloMarca)

__all__ = [
    "Role", "User", "Supplier", "Category", "Product", "Customer", "Branch", "BranchStock", "CompanySetting", "Seller", "CommissionPayment", "MechanicPayment", "SalesGoal",
    "Sale", "SaleDetail", "Payment", "InventoryMovement",
    "PurchaseInvoice", "PurchaseInvoiceDetail", "SupplierPayment",
    "SupplierOrder", "SupplierOrderDetail",
    "DeliveryGuide", "DeliveryGuideDetail",
    "DispatchGuide", "DispatchGuideDetail",
    "Employee", "Expense", "Attendance", "LeaveRequest", "Advance",
    "BiometricDevice", "EmployeeFingerprint",
    "SriConfig", "Retencion",
    "NotaCredito", "NotaCreditoDetail",
    "AuditLog", "PushSubscription",
    "FacturaRecibida",
    "AsistenteConversacion", "AsistenteConocimiento",
    "StockTransfer", "StockTransferDetail",
    "CajaDia",
    "ConteoInventario", "ConteoDetalle",
    "HistorialVenta", "HistorialVentaDetalle", "HistorialVentaPago",
    "HistorialCompra", "HistorialCompraDetalle", "HistorialCompraPago",
    "HistorialArticuloMarca",
]
