export type Role = "user" | "bot";

export interface Message {
  id: string;
  role: Role;
  content: string;
  time: string;
  error?: boolean;
  link?: { href: string; label: string };
}

// Trạng thái tài liệu do backend trả về (backend/app/schemas/document.py)
export interface DocumentStatus {
  id: string;
  file: string;
  status: "queued" | "processing" | "done" | "failed";
  created_at: string;
  page_count: number | null;
  error: string | null;
}
