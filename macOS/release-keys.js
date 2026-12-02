'use strict';

const RELEASE_PUBLIC_KEYS = Object.freeze([
  'RWRRXpxw2Wq4fH9TAGhG1WStid5cF87JVvp++7Sn6LrhzW8YBsfLGfTU',
  'RWQ0Rlw5/hhzR3NppzY23r269avcIHgsXBIVmPa0yGX/8pDYytXfvsTO',
].filter((k) => typeof k === 'string' && k.length > 0));

module.exports = { RELEASE_PUBLIC_KEYS };
