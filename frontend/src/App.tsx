import { useEffect, useRef, useState } from "react";
import ChatHeader from "./components/ChatHeader";
import Composer from "./components/Composer";
import EmptyState from "./components/EmptyState";
import MessageBubble from "./components/MessageBubble";
import TypingIndicator from "./components/TypingIndicator";
import { getDocument, nowTime, sendChat, uploadDocument } from "./lib/api";
import type { DocumentStatus, Message } from "./types";

const POLL_MS = 2000;

function describe(doc: DocumentStatus): Partial<Message> {
  switch (doc.status) {
    case "queued":
      return { content: `Đã nhận ${doc.file}. Đang chờ xử lý…` };
    case "processing":
      return { content: `Đang đọc ${doc.file}…` };
    case "done":
      return {
        content: `Đã xử lý xong ${doc.file} (${doc.page_count} trang).`,
        link: { href: `/api/documents/${doc.id}/html`, label: "Xem kết quả" },
      };
    case "failed":
      return { content: doc.error ?? `Không xử lý được ${doc.file}.`, error: true };
  }
}

export default function App() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  // Tự cuộn xuống tin nhắn mới nhất
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  async function handleSend(text: string) {
    const userMsg: Message = { id: crypto.randomUUID(), role: "user", content: text, time: nowTime() };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);

    try {
      const reply = await sendChat(text);
      setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: "bot", content: reply, time: nowTime() }]);
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: crypto.randomUUID(),
          role: "bot",
          content:
            err instanceof TypeError
              ? "Không kết nối được backend. Kiểm tra FastAPI đã chạy chưa nhé."
              : (err as Error).message,
          time: nowTime(),
          error: true,
        },
      ]);
    } finally {
      setLoading(false);
    }
  }

  // Upload PDF → backend trả ngay "queued" → hỏi lại mỗi 2 giây cho tới khi xong / lỗi
  async function handleUpload(file: File) {
    const botId = crypto.randomUUID();
    const update = (patch: Partial<Message>) =>
      setMessages((prev) => prev.map((m) => (m.id === botId ? { ...m, ...patch, time: nowTime() } : m)));
    setMessages((prev) => [
      ...prev,
      { id: crypto.randomUUID(), role: "user", content: `📎 ${file.name}`, time: nowTime() },
      { id: botId, role: "bot", content: `Đang tải lên ${file.name}…`, time: nowTime() },
    ]);

    try {
      let doc = await uploadDocument(file);
      while (doc.status === "queued" || doc.status === "processing") {
        update(describe(doc));
        await new Promise((r) => setTimeout(r, POLL_MS));
        doc = await getDocument(doc.id);
      }
      update(describe(doc));
    } catch (err) {
      update({
        content: err instanceof TypeError ? "Không kết nối được backend." : (err as Error).message,
        error: true,
      });
    }
  }

  const isEmpty = messages.length === 0;

  return (
    <div className="flex min-h-dvh items-center justify-center sm:p-6">
      <div className="flex h-dvh w-full max-w-5xl flex-col overflow-hidden bg-surface sm:h-[min(880px,calc(100dvh-48px))] sm:rounded-[40px] sm:shadow-[0_30px_80px_-30px_rgb(23_23_28/0.35)] sm:ring-1 sm:ring-white">
        <ChatHeader onNewChat={() => setMessages([])} canReset={!isEmpty && !loading} />

        <main className={`flex-1 px-5 sm:px-8 ${isEmpty ? "overflow-hidden" : "overflow-y-auto"}`}>
          {isEmpty ? (
            <EmptyState />
          ) : (
            <div className="flex flex-col gap-5 py-6">
              {messages.map((m) => (
                <MessageBubble key={m.id} message={m} />
              ))}
              {loading && <TypingIndicator />}
              <div ref={bottomRef} />
            </div>
          )}
        </main>

        <Composer onSend={handleSend} onUpload={handleUpload} disabled={loading} />
      </div>
    </div>
  );
}
