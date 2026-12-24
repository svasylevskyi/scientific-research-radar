import { ResourceNotice } from "../components/ResourceNotice";
import { Box, CircularProgress } from "@mui/material";
import type { PropsWithChildren } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { useAuth } from "./AuthContext";
import { site } from "../appHosts";

export function RequireAuth({ children }: PropsWithChildren) {
  const { user, isInitializing, initializationError, initializationRetryAt, initializationRetrying, retryInitialization } = useAuth();
  const location = useLocation();

  if (isInitializing) {
    return (
      <Box
        role="status"
        aria-label="Restoring your session"
        sx={{ minHeight: "100%", display: "grid", placeItems: "center" }}
      >
        <CircularProgress size={32} />
      </Box>
    );
  }

  if (initializationError && !user) {
    return <Box sx={{ p: 3 }}><ResourceNotice error={initializationError} retryAt={initializationRetryAt}
      retrying={initializationRetrying} refresh={retryInitialization} /></Box>;
  }

  if (!user) {
    return <Navigate to={site === "admin" ? "/admin/login" : "/radar/login"} replace
      state={{ from: location.pathname + location.search + location.hash }} />;
  }

  return children;
}
