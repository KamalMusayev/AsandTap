import type { Role } from "./types";
// Display labels only. The authoritative role list comes from /api/health (retrieval.roles).
export const ROLE_LABEL: Record<string, string> = {
  admin: "Admin", manager: "Menecer", production: "İstehsal", maintenance: "Texniki xidmət",
  quality: "Keyfiyyət", warehouse: "Anbar", sales: "Satış", hse: "Təhlükəsizlik (HSE)",
};
export const DEFAULT_ROLES: Role[] = ["manager", "admin", "production", "maintenance", "quality", "warehouse", "sales", "hse"];
export const roleLabel = (r: string) => ROLE_LABEL[r] ?? r;
