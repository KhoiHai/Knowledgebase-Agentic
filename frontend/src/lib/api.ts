// Mọi lời gọi backend gom về đây
import type { DocumentStatus } from "../types";

export async function sendChat(message: string): Promise<string> {
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message }),
  });
  const data = await readJson<{ reply: string }>(res);
  return data.reply;
}

// Upload PDF: gửi dạng multipart/form-data. KHÔNG tự đặt Content-Type — trình duyệt tự ghi kèm "boundary".
export async function uploadDocument(file: File): Promise<DocumentStatus> {
  const form = new FormData();
  form.append("file", file);
  return readJson<DocumentStatus>(await fetch("/api/documents", { method: "POST", body: form }));
}

export async function getDocument(id: string): Promise<DocumentStatus> {
  return readJson<DocumentStatus>(await fetch(`/api/documents/${id}`));
}

async function readJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    // Lấy thông báo lỗi từ FastAPI ({"detail": "..."}) nếu có
    const body = await res.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : `Lỗi máy chủ (HTTP ${res.status})`);
  }
  return res.json();
}

export function nowTime(): string {
  return new Date().toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
}
