import { describe, expect, it } from 'vitest';
import { conversationSizeLabel, rotateOfferBytes } from '../rotate-offer/size';
import { rotateOfferFlag } from './rotate-offer-flag';

describe('conversation size words', () => {
    it('speaks decimal megabytes below a gigabyte and gigabytes above', () => {
        expect(conversationSizeLabel(612_000_000)).toBe('612 mb');
        expect(conversationSizeLabel(500_400_000)).toBe('500 mb');
        expect(conversationSizeLabel(1_250_000_000)).toBe('1.3 gb');
    });
});

describe('rotateOfferBytes', () => {
    it('is the size only for an offered row with a measured size', () => {
        expect(rotateOfferBytes({ rotate_offer: true, conversation_bytes: 612_000_000 })).toBe(612_000_000);
        expect(rotateOfferBytes({ rotate_offer: false, conversation_bytes: 612_000_000 })).toBe(0);
        expect(rotateOfferBytes({ rotate_offer: true, conversation_bytes: null })).toBe(0);
        expect(rotateOfferBytes({ conversation_bytes: 612_000_000 })).toBe(0);
    });
});

describe('rotateOfferFlag', () => {
    it('draws one muted line naming the size for an offered row', () => {
        const flag = rotateOfferFlag({ rotate_offer: true, conversation_bytes: 612_000_000 });
        expect(flag?.kind).toBe('rotate');
        expect(flag?.tone).toBe('muted');
        expect(flag?.text).toContain('612 mb');
    });

    it('draws nothing for a row that is not offered or not measured', () => {
        expect(rotateOfferFlag({ rotate_offer: false, conversation_bytes: 10_000_000 })).toBeNull();
        expect(rotateOfferFlag({ rotate_offer: true })).toBeNull();
        expect(rotateOfferFlag({})).toBeNull();
    });
});
