import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "青岚量化 · 股票研究工作台",
  description: "从A股数据到模型验证与策略回测，一站式量化研究工作台。",
  icons: {
    icon: "/favicon.svg",
    shortcut: "/favicon.svg",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN">
      <body className="antialiased">{children}</body>
    </html>
  );
}
