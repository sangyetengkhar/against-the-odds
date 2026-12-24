// An error that carries an HTTP status code and a safe, user-facing message.
// Throw it anywhere; the central error handler turns it into a JSON response.
export class AppError extends Error {
  constructor(statusCode, message, details) {
    super(message);
    this.name = 'AppError';
    this.statusCode = statusCode;
    this.details = details; // optional, e.g. field-level validation errors
  }
}

export const badRequest = (message, details) => new AppError(400, message, details);
export const unauthorized = (message = 'Authentication required') => new AppError(401, message);
export const forbidden = (message = 'You do not have access to this resource') => new AppError(403, message);
export const notFound = (message = 'Resource not found') => new AppError(404, message);
export const conflict = (message) => new AppError(409, message);
export const serviceUnavailable = (message) => new AppError(503, message);
