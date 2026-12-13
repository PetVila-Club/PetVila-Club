/** Tipos mínimos da biblioteca do QZ Tray (https://qz.io/api) usados pela impressão de etiquetas. */
declare module 'qz-tray' {
  type Resolver<T> = (resolve: (value: T) => void, reject: (reason?: unknown) => void) => void;
  interface QzConfig { readonly __brand: 'QzConfig' }
  interface PrintData {
    type: 'raw' | 'pixel';
    format: 'command' | 'pdf' | 'html' | 'image';
    flavor: 'base64' | 'plain' | 'file';
    data: string;
    options?: Record<string, unknown>;
  }
  const qz: {
    websocket: {
      connect(options?: { retries?: number; delay?: number; host?: string | string[] }): Promise<void>;
      disconnect(): Promise<void>;
      isActive(): boolean;
      setClosedCallbacks(cb: (event: unknown) => void): void;
    };
    security: {
      setCertificatePromise(handler: Resolver<string>, options?: { rejectOnFailure?: boolean }): void;
      setSignatureAlgorithm(algorithm: 'SHA1' | 'SHA256' | 'SHA512'): void;
      setSignaturePromise(factory: (toSign: string) => Resolver<string>): void;
    };
    printers: {
      find(query?: string): Promise<string | string[]>;
      getDefault(): Promise<string>;
    };
    configs: {
      create(printer: string, options?: Record<string, unknown>): QzConfig;
    };
    print(config: QzConfig, data: (PrintData | string)[]): Promise<void>;
    api: { getVersion(): Promise<string> };
  };
  export default qz;
}
