import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import { ThemedDialogProvider } from "@/components/ThemedDialog";
import { ThemeProvider } from "@/components/ThemeProvider";
import "./globals.css";

const APP_NAME = process.env.NEXT_PUBLIC_APP_DISPLAY_NAME || "Multi-Bot ADE";

const inter = Inter({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-inter",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: APP_NAME,
  description: "Plataforma personal de coordinación y operación de agentes persistentes",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="es"
      data-theme="ai-native"
      suppressHydrationWarning
      className={`${inter.variable} ${jetbrainsMono.variable}`}
    >
      <body className="min-h-screen bg-canvas text-foreground antialiased">
        <ThemeProvider>
          <ThemedDialogProvider>{children}</ThemedDialogProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
