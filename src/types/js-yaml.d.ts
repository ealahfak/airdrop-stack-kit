declare module "js-yaml" {
  export function load(input: string, opts?: Record<string, unknown>): unknown;
  export function dump(input: unknown, opts?: Record<string, unknown>): string;
}
