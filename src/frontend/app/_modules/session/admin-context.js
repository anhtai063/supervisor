'use client';

import {createContext, useContext} from 'react';

export const AdminContext = createContext(null);

export function useAdmin() {
  return useContext(AdminContext);
}
