import "@testing-library/jest-dom";

// JSDOM does not implement scrollIntoView
Element.prototype.scrollIntoView = () => {};
