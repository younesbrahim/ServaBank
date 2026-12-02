export type Role = 'ADMIN' | 'MANAGER' | 'TELLER' | 'CUSTOMER';

export type AuthenticatedUser = {
  id: number;
  username: string;
  role: Role;
  client_id?: number | null;
  branch_id?: number | null;
};
