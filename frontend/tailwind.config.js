/** Design tokens live here (and as CSS variables in index.css). */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        navy: { DEFAULT: "#142B3F", 700: "#1B3A52", 600: "#244B68", 500: "#2F5F82" },
        teal: { DEFAULT: "#0D9488", 600: "#0B7C72", 50: "#E6F6F4", 100: "#C8EDE8" },
        workspace: "#F4F7FA",
        surface: "#FFFFFF",
        muted: "#64748B",
        ink: "#0F2233",
        line: "#E2E8F0",
        highlight: "#FDE68A",
      },
      fontFamily: { sans: ["Inter Variable", "Inter", "ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "sans-serif"] },
      borderRadius: { xl: "0.75rem", lg: "0.5rem" },
      boxShadow: { card: "0 1px 2px rgba(15,34,51,.05), 0 1px 3px rgba(15,34,51,.06)", pop: "0 8px 24px rgba(15,34,51,.14)" },
    },
  },
  plugins: [],
};
