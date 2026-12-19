export class NameMemory {
  private id: string | null = null;
  private name = '';

  resolve(id: string | null, name: string): string {
    if (name) {
      this.id = id;
      this.name = name;
      return name;
    }
    return id !== null && id === this.id ? this.name : '';
  }
}
