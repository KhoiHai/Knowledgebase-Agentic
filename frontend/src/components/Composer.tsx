import { ArrowUp, Paperclip } from "lucide-react";
import { useRef, useState, type ChangeEvent, type FormEvent } from "react";

interface Props {
  onSend: (text: string) => void;
  onUpload: (file: File) => void;
  disabled: boolean;
}

export default function Composer({ onSend, onUpload, disabled }: Props) {
  const [text, setText] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const canSend = text.trim() !== "" && !disabled;

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!canSend) return;
    onSend(text.trim());
    setText("");
  }

  function handleFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = ""; // cho phép chọn lại cùng file
    if (file) onUpload(file);
  }

  return (
    <div className="px-5 pt-2 pb-5 sm:px-8 sm:pb-7">
      <form onSubmit={handleSubmit} className="flex items-center gap-2 rounded-full bg-white p-2 shadow-soft ring-1 ring-black/5">
        <input ref={fileRef} type="file" accept="application/pdf,.pdf" onChange={handleFile} hidden />
        <button
          type="button"
          onClick={() => fileRef.current?.click()}
          title="Tải lên tài liệu PDF"
          aria-label="Tải lên tài liệu PDF"
          className="grid size-11 shrink-0 place-items-center rounded-full text-muted transition hover:text-brand-600"
        >
          <Paperclip className="size-5" />
        </button>
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Hỏi về tài liệu của công ty..."
          autoFocus
          className="h-11 min-w-0 flex-1 bg-transparent text-[15px] outline-none placeholder:text-muted"
        />
        <button
          type="submit"
          disabled={!canSend}
          aria-label="Gửi"
          className="grid size-12 shrink-0 place-items-center rounded-full bg-gradient-to-br from-brand-400 to-brand-600 text-white shadow-glow ring-4 ring-brand-100 transition hover:scale-105 disabled:scale-100 disabled:from-neutral-300 disabled:to-neutral-300 disabled:shadow-none disabled:ring-transparent"
        >
          <ArrowUp className="size-5" strokeWidth={2.5} />
        </button>
      </form>
    </div>
  );
}
