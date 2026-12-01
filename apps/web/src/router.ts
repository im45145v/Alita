import { useEffect, useState } from "react";

export function currentRoute(): string {
  return window.location.hash.replace(/^#/, "") || "/";
}

export function navigate(path: string): void {
  window.location.hash = path;
}

export function useRoute(): string {
  const [route, setRoute] = useState(currentRoute());
  useEffect(() => {
    const onChange = () => {
      setRoute(currentRoute());
      window.scrollTo?.(0, 0);
    };
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

export function match(
  pattern: string,
  route: string,
): Record<string, string> | null {
  const p = pattern.split("/").filter(Boolean);
  const r = route.split("?")[0].split("/").filter(Boolean);
  if (p.length !== r.length) return null;
  const params: Record<string, string> = {};
  for (let i = 0; i < p.length; i++) {
    if (p[i].startsWith(":")) params[p[i].slice(1)] = decodeURIComponent(r[i]);
    else if (p[i] !== r[i]) return null;
  }
  return params;
}
