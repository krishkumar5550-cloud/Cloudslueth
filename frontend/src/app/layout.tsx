import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "CloudSleuth — Engineering Foundation",
  description:
    "Infrastructure incident investigation and cloud cost intelligence platform.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-950 text-slate-100 antialiased">
        {children}
      </body>
    </html>
  );
}
