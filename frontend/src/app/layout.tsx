import type { Metadata } from "next";
import { AppShell } from "@/components/AppShell";
import { SimulationProvider } from "@/components/SimulationProvider";
import "./globals.css";

export const metadata: Metadata = {
  title: "CloudSleuth — Infrastructure Intelligence",
  description:
    "Infrastructure incident investigation and cloud cost intelligence platform.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body className="min-h-screen bg-[#0B0D0F] text-[#E8ECEF] antialiased">
        <SimulationProvider>
          <AppShell>{children}</AppShell>
        </SimulationProvider>
      </body>
    </html>
  );
}
