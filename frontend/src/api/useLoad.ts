import { useEffect, useState } from "react";

/** Load something when the screen opens and whenever `deps` change; an answer that comes too late is dropped. */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[]): { data: T | null; error: unknown } {
  const [state, setState] = useState<{ data: T | null; error: unknown }>({ data: null, error: null });
  useEffect(() => {
    let current = true;
    setState({ data: null, error: null });
    load().then((data) => current && setState({ data, error: null }), (error) => current && setState({ data: null, error }));
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return state;
}
