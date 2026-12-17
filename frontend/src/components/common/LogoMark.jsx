import React from 'react';
import mark from '../../assets/samanvaya-mark.png';

/** Samanvaya "S" mark: the brand's gradient lockup mark. Decorative; the name is always written beside it. */
export function LogoMark({ size = 20 }) {
  return <img src={mark} width={size} height={size} alt="" aria-hidden="true" style={{ display: 'block', flex: 'none' }} />;
}
