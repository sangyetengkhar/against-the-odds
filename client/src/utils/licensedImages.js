// Club crests and competition emblems belong to their owners, and the football data provider cannot
// license them. Until the app has permission to show them, it draws team initials and requests no
// images. The API still returns the image addresses and the components still receive them, so
// setting this to true brings the images back.
export const SHOW_LICENSED_IMAGES = false;
