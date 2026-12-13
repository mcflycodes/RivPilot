#include "pose.h"

namespace {
#define DIM 18
#define EDIM 18
#define MEDIM 18
typedef void (*Hfun)(double *, double *, double *);
const static double MAHA_THRESH_4 = 7.814727903251177;
const static double MAHA_THRESH_10 = 7.814727903251177;
const static double MAHA_THRESH_13 = 7.814727903251177;
const static double MAHA_THRESH_14 = 7.814727903251177;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_7427568380674083111) {
   out_7427568380674083111[0] = delta_x[0] + nom_x[0];
   out_7427568380674083111[1] = delta_x[1] + nom_x[1];
   out_7427568380674083111[2] = delta_x[2] + nom_x[2];
   out_7427568380674083111[3] = delta_x[3] + nom_x[3];
   out_7427568380674083111[4] = delta_x[4] + nom_x[4];
   out_7427568380674083111[5] = delta_x[5] + nom_x[5];
   out_7427568380674083111[6] = delta_x[6] + nom_x[6];
   out_7427568380674083111[7] = delta_x[7] + nom_x[7];
   out_7427568380674083111[8] = delta_x[8] + nom_x[8];
   out_7427568380674083111[9] = delta_x[9] + nom_x[9];
   out_7427568380674083111[10] = delta_x[10] + nom_x[10];
   out_7427568380674083111[11] = delta_x[11] + nom_x[11];
   out_7427568380674083111[12] = delta_x[12] + nom_x[12];
   out_7427568380674083111[13] = delta_x[13] + nom_x[13];
   out_7427568380674083111[14] = delta_x[14] + nom_x[14];
   out_7427568380674083111[15] = delta_x[15] + nom_x[15];
   out_7427568380674083111[16] = delta_x[16] + nom_x[16];
   out_7427568380674083111[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_4239682945673382461) {
   out_4239682945673382461[0] = -nom_x[0] + true_x[0];
   out_4239682945673382461[1] = -nom_x[1] + true_x[1];
   out_4239682945673382461[2] = -nom_x[2] + true_x[2];
   out_4239682945673382461[3] = -nom_x[3] + true_x[3];
   out_4239682945673382461[4] = -nom_x[4] + true_x[4];
   out_4239682945673382461[5] = -nom_x[5] + true_x[5];
   out_4239682945673382461[6] = -nom_x[6] + true_x[6];
   out_4239682945673382461[7] = -nom_x[7] + true_x[7];
   out_4239682945673382461[8] = -nom_x[8] + true_x[8];
   out_4239682945673382461[9] = -nom_x[9] + true_x[9];
   out_4239682945673382461[10] = -nom_x[10] + true_x[10];
   out_4239682945673382461[11] = -nom_x[11] + true_x[11];
   out_4239682945673382461[12] = -nom_x[12] + true_x[12];
   out_4239682945673382461[13] = -nom_x[13] + true_x[13];
   out_4239682945673382461[14] = -nom_x[14] + true_x[14];
   out_4239682945673382461[15] = -nom_x[15] + true_x[15];
   out_4239682945673382461[16] = -nom_x[16] + true_x[16];
   out_4239682945673382461[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_422339979884935738) {
   out_422339979884935738[0] = 1.0;
   out_422339979884935738[1] = 0.0;
   out_422339979884935738[2] = 0.0;
   out_422339979884935738[3] = 0.0;
   out_422339979884935738[4] = 0.0;
   out_422339979884935738[5] = 0.0;
   out_422339979884935738[6] = 0.0;
   out_422339979884935738[7] = 0.0;
   out_422339979884935738[8] = 0.0;
   out_422339979884935738[9] = 0.0;
   out_422339979884935738[10] = 0.0;
   out_422339979884935738[11] = 0.0;
   out_422339979884935738[12] = 0.0;
   out_422339979884935738[13] = 0.0;
   out_422339979884935738[14] = 0.0;
   out_422339979884935738[15] = 0.0;
   out_422339979884935738[16] = 0.0;
   out_422339979884935738[17] = 0.0;
   out_422339979884935738[18] = 0.0;
   out_422339979884935738[19] = 1.0;
   out_422339979884935738[20] = 0.0;
   out_422339979884935738[21] = 0.0;
   out_422339979884935738[22] = 0.0;
   out_422339979884935738[23] = 0.0;
   out_422339979884935738[24] = 0.0;
   out_422339979884935738[25] = 0.0;
   out_422339979884935738[26] = 0.0;
   out_422339979884935738[27] = 0.0;
   out_422339979884935738[28] = 0.0;
   out_422339979884935738[29] = 0.0;
   out_422339979884935738[30] = 0.0;
   out_422339979884935738[31] = 0.0;
   out_422339979884935738[32] = 0.0;
   out_422339979884935738[33] = 0.0;
   out_422339979884935738[34] = 0.0;
   out_422339979884935738[35] = 0.0;
   out_422339979884935738[36] = 0.0;
   out_422339979884935738[37] = 0.0;
   out_422339979884935738[38] = 1.0;
   out_422339979884935738[39] = 0.0;
   out_422339979884935738[40] = 0.0;
   out_422339979884935738[41] = 0.0;
   out_422339979884935738[42] = 0.0;
   out_422339979884935738[43] = 0.0;
   out_422339979884935738[44] = 0.0;
   out_422339979884935738[45] = 0.0;
   out_422339979884935738[46] = 0.0;
   out_422339979884935738[47] = 0.0;
   out_422339979884935738[48] = 0.0;
   out_422339979884935738[49] = 0.0;
   out_422339979884935738[50] = 0.0;
   out_422339979884935738[51] = 0.0;
   out_422339979884935738[52] = 0.0;
   out_422339979884935738[53] = 0.0;
   out_422339979884935738[54] = 0.0;
   out_422339979884935738[55] = 0.0;
   out_422339979884935738[56] = 0.0;
   out_422339979884935738[57] = 1.0;
   out_422339979884935738[58] = 0.0;
   out_422339979884935738[59] = 0.0;
   out_422339979884935738[60] = 0.0;
   out_422339979884935738[61] = 0.0;
   out_422339979884935738[62] = 0.0;
   out_422339979884935738[63] = 0.0;
   out_422339979884935738[64] = 0.0;
   out_422339979884935738[65] = 0.0;
   out_422339979884935738[66] = 0.0;
   out_422339979884935738[67] = 0.0;
   out_422339979884935738[68] = 0.0;
   out_422339979884935738[69] = 0.0;
   out_422339979884935738[70] = 0.0;
   out_422339979884935738[71] = 0.0;
   out_422339979884935738[72] = 0.0;
   out_422339979884935738[73] = 0.0;
   out_422339979884935738[74] = 0.0;
   out_422339979884935738[75] = 0.0;
   out_422339979884935738[76] = 1.0;
   out_422339979884935738[77] = 0.0;
   out_422339979884935738[78] = 0.0;
   out_422339979884935738[79] = 0.0;
   out_422339979884935738[80] = 0.0;
   out_422339979884935738[81] = 0.0;
   out_422339979884935738[82] = 0.0;
   out_422339979884935738[83] = 0.0;
   out_422339979884935738[84] = 0.0;
   out_422339979884935738[85] = 0.0;
   out_422339979884935738[86] = 0.0;
   out_422339979884935738[87] = 0.0;
   out_422339979884935738[88] = 0.0;
   out_422339979884935738[89] = 0.0;
   out_422339979884935738[90] = 0.0;
   out_422339979884935738[91] = 0.0;
   out_422339979884935738[92] = 0.0;
   out_422339979884935738[93] = 0.0;
   out_422339979884935738[94] = 0.0;
   out_422339979884935738[95] = 1.0;
   out_422339979884935738[96] = 0.0;
   out_422339979884935738[97] = 0.0;
   out_422339979884935738[98] = 0.0;
   out_422339979884935738[99] = 0.0;
   out_422339979884935738[100] = 0.0;
   out_422339979884935738[101] = 0.0;
   out_422339979884935738[102] = 0.0;
   out_422339979884935738[103] = 0.0;
   out_422339979884935738[104] = 0.0;
   out_422339979884935738[105] = 0.0;
   out_422339979884935738[106] = 0.0;
   out_422339979884935738[107] = 0.0;
   out_422339979884935738[108] = 0.0;
   out_422339979884935738[109] = 0.0;
   out_422339979884935738[110] = 0.0;
   out_422339979884935738[111] = 0.0;
   out_422339979884935738[112] = 0.0;
   out_422339979884935738[113] = 0.0;
   out_422339979884935738[114] = 1.0;
   out_422339979884935738[115] = 0.0;
   out_422339979884935738[116] = 0.0;
   out_422339979884935738[117] = 0.0;
   out_422339979884935738[118] = 0.0;
   out_422339979884935738[119] = 0.0;
   out_422339979884935738[120] = 0.0;
   out_422339979884935738[121] = 0.0;
   out_422339979884935738[122] = 0.0;
   out_422339979884935738[123] = 0.0;
   out_422339979884935738[124] = 0.0;
   out_422339979884935738[125] = 0.0;
   out_422339979884935738[126] = 0.0;
   out_422339979884935738[127] = 0.0;
   out_422339979884935738[128] = 0.0;
   out_422339979884935738[129] = 0.0;
   out_422339979884935738[130] = 0.0;
   out_422339979884935738[131] = 0.0;
   out_422339979884935738[132] = 0.0;
   out_422339979884935738[133] = 1.0;
   out_422339979884935738[134] = 0.0;
   out_422339979884935738[135] = 0.0;
   out_422339979884935738[136] = 0.0;
   out_422339979884935738[137] = 0.0;
   out_422339979884935738[138] = 0.0;
   out_422339979884935738[139] = 0.0;
   out_422339979884935738[140] = 0.0;
   out_422339979884935738[141] = 0.0;
   out_422339979884935738[142] = 0.0;
   out_422339979884935738[143] = 0.0;
   out_422339979884935738[144] = 0.0;
   out_422339979884935738[145] = 0.0;
   out_422339979884935738[146] = 0.0;
   out_422339979884935738[147] = 0.0;
   out_422339979884935738[148] = 0.0;
   out_422339979884935738[149] = 0.0;
   out_422339979884935738[150] = 0.0;
   out_422339979884935738[151] = 0.0;
   out_422339979884935738[152] = 1.0;
   out_422339979884935738[153] = 0.0;
   out_422339979884935738[154] = 0.0;
   out_422339979884935738[155] = 0.0;
   out_422339979884935738[156] = 0.0;
   out_422339979884935738[157] = 0.0;
   out_422339979884935738[158] = 0.0;
   out_422339979884935738[159] = 0.0;
   out_422339979884935738[160] = 0.0;
   out_422339979884935738[161] = 0.0;
   out_422339979884935738[162] = 0.0;
   out_422339979884935738[163] = 0.0;
   out_422339979884935738[164] = 0.0;
   out_422339979884935738[165] = 0.0;
   out_422339979884935738[166] = 0.0;
   out_422339979884935738[167] = 0.0;
   out_422339979884935738[168] = 0.0;
   out_422339979884935738[169] = 0.0;
   out_422339979884935738[170] = 0.0;
   out_422339979884935738[171] = 1.0;
   out_422339979884935738[172] = 0.0;
   out_422339979884935738[173] = 0.0;
   out_422339979884935738[174] = 0.0;
   out_422339979884935738[175] = 0.0;
   out_422339979884935738[176] = 0.0;
   out_422339979884935738[177] = 0.0;
   out_422339979884935738[178] = 0.0;
   out_422339979884935738[179] = 0.0;
   out_422339979884935738[180] = 0.0;
   out_422339979884935738[181] = 0.0;
   out_422339979884935738[182] = 0.0;
   out_422339979884935738[183] = 0.0;
   out_422339979884935738[184] = 0.0;
   out_422339979884935738[185] = 0.0;
   out_422339979884935738[186] = 0.0;
   out_422339979884935738[187] = 0.0;
   out_422339979884935738[188] = 0.0;
   out_422339979884935738[189] = 0.0;
   out_422339979884935738[190] = 1.0;
   out_422339979884935738[191] = 0.0;
   out_422339979884935738[192] = 0.0;
   out_422339979884935738[193] = 0.0;
   out_422339979884935738[194] = 0.0;
   out_422339979884935738[195] = 0.0;
   out_422339979884935738[196] = 0.0;
   out_422339979884935738[197] = 0.0;
   out_422339979884935738[198] = 0.0;
   out_422339979884935738[199] = 0.0;
   out_422339979884935738[200] = 0.0;
   out_422339979884935738[201] = 0.0;
   out_422339979884935738[202] = 0.0;
   out_422339979884935738[203] = 0.0;
   out_422339979884935738[204] = 0.0;
   out_422339979884935738[205] = 0.0;
   out_422339979884935738[206] = 0.0;
   out_422339979884935738[207] = 0.0;
   out_422339979884935738[208] = 0.0;
   out_422339979884935738[209] = 1.0;
   out_422339979884935738[210] = 0.0;
   out_422339979884935738[211] = 0.0;
   out_422339979884935738[212] = 0.0;
   out_422339979884935738[213] = 0.0;
   out_422339979884935738[214] = 0.0;
   out_422339979884935738[215] = 0.0;
   out_422339979884935738[216] = 0.0;
   out_422339979884935738[217] = 0.0;
   out_422339979884935738[218] = 0.0;
   out_422339979884935738[219] = 0.0;
   out_422339979884935738[220] = 0.0;
   out_422339979884935738[221] = 0.0;
   out_422339979884935738[222] = 0.0;
   out_422339979884935738[223] = 0.0;
   out_422339979884935738[224] = 0.0;
   out_422339979884935738[225] = 0.0;
   out_422339979884935738[226] = 0.0;
   out_422339979884935738[227] = 0.0;
   out_422339979884935738[228] = 1.0;
   out_422339979884935738[229] = 0.0;
   out_422339979884935738[230] = 0.0;
   out_422339979884935738[231] = 0.0;
   out_422339979884935738[232] = 0.0;
   out_422339979884935738[233] = 0.0;
   out_422339979884935738[234] = 0.0;
   out_422339979884935738[235] = 0.0;
   out_422339979884935738[236] = 0.0;
   out_422339979884935738[237] = 0.0;
   out_422339979884935738[238] = 0.0;
   out_422339979884935738[239] = 0.0;
   out_422339979884935738[240] = 0.0;
   out_422339979884935738[241] = 0.0;
   out_422339979884935738[242] = 0.0;
   out_422339979884935738[243] = 0.0;
   out_422339979884935738[244] = 0.0;
   out_422339979884935738[245] = 0.0;
   out_422339979884935738[246] = 0.0;
   out_422339979884935738[247] = 1.0;
   out_422339979884935738[248] = 0.0;
   out_422339979884935738[249] = 0.0;
   out_422339979884935738[250] = 0.0;
   out_422339979884935738[251] = 0.0;
   out_422339979884935738[252] = 0.0;
   out_422339979884935738[253] = 0.0;
   out_422339979884935738[254] = 0.0;
   out_422339979884935738[255] = 0.0;
   out_422339979884935738[256] = 0.0;
   out_422339979884935738[257] = 0.0;
   out_422339979884935738[258] = 0.0;
   out_422339979884935738[259] = 0.0;
   out_422339979884935738[260] = 0.0;
   out_422339979884935738[261] = 0.0;
   out_422339979884935738[262] = 0.0;
   out_422339979884935738[263] = 0.0;
   out_422339979884935738[264] = 0.0;
   out_422339979884935738[265] = 0.0;
   out_422339979884935738[266] = 1.0;
   out_422339979884935738[267] = 0.0;
   out_422339979884935738[268] = 0.0;
   out_422339979884935738[269] = 0.0;
   out_422339979884935738[270] = 0.0;
   out_422339979884935738[271] = 0.0;
   out_422339979884935738[272] = 0.0;
   out_422339979884935738[273] = 0.0;
   out_422339979884935738[274] = 0.0;
   out_422339979884935738[275] = 0.0;
   out_422339979884935738[276] = 0.0;
   out_422339979884935738[277] = 0.0;
   out_422339979884935738[278] = 0.0;
   out_422339979884935738[279] = 0.0;
   out_422339979884935738[280] = 0.0;
   out_422339979884935738[281] = 0.0;
   out_422339979884935738[282] = 0.0;
   out_422339979884935738[283] = 0.0;
   out_422339979884935738[284] = 0.0;
   out_422339979884935738[285] = 1.0;
   out_422339979884935738[286] = 0.0;
   out_422339979884935738[287] = 0.0;
   out_422339979884935738[288] = 0.0;
   out_422339979884935738[289] = 0.0;
   out_422339979884935738[290] = 0.0;
   out_422339979884935738[291] = 0.0;
   out_422339979884935738[292] = 0.0;
   out_422339979884935738[293] = 0.0;
   out_422339979884935738[294] = 0.0;
   out_422339979884935738[295] = 0.0;
   out_422339979884935738[296] = 0.0;
   out_422339979884935738[297] = 0.0;
   out_422339979884935738[298] = 0.0;
   out_422339979884935738[299] = 0.0;
   out_422339979884935738[300] = 0.0;
   out_422339979884935738[301] = 0.0;
   out_422339979884935738[302] = 0.0;
   out_422339979884935738[303] = 0.0;
   out_422339979884935738[304] = 1.0;
   out_422339979884935738[305] = 0.0;
   out_422339979884935738[306] = 0.0;
   out_422339979884935738[307] = 0.0;
   out_422339979884935738[308] = 0.0;
   out_422339979884935738[309] = 0.0;
   out_422339979884935738[310] = 0.0;
   out_422339979884935738[311] = 0.0;
   out_422339979884935738[312] = 0.0;
   out_422339979884935738[313] = 0.0;
   out_422339979884935738[314] = 0.0;
   out_422339979884935738[315] = 0.0;
   out_422339979884935738[316] = 0.0;
   out_422339979884935738[317] = 0.0;
   out_422339979884935738[318] = 0.0;
   out_422339979884935738[319] = 0.0;
   out_422339979884935738[320] = 0.0;
   out_422339979884935738[321] = 0.0;
   out_422339979884935738[322] = 0.0;
   out_422339979884935738[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_505535942216175106) {
   out_505535942216175106[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_505535942216175106[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_505535942216175106[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_505535942216175106[3] = dt*state[12] + state[3];
   out_505535942216175106[4] = dt*state[13] + state[4];
   out_505535942216175106[5] = dt*state[14] + state[5];
   out_505535942216175106[6] = state[6];
   out_505535942216175106[7] = state[7];
   out_505535942216175106[8] = state[8];
   out_505535942216175106[9] = state[9];
   out_505535942216175106[10] = state[10];
   out_505535942216175106[11] = state[11];
   out_505535942216175106[12] = state[12];
   out_505535942216175106[13] = state[13];
   out_505535942216175106[14] = state[14];
   out_505535942216175106[15] = state[15];
   out_505535942216175106[16] = state[16];
   out_505535942216175106[17] = state[17];
}
void F_fun(double *state, double dt, double *out_3898775703065755064) {
   out_3898775703065755064[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3898775703065755064[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3898775703065755064[2] = 0;
   out_3898775703065755064[3] = 0;
   out_3898775703065755064[4] = 0;
   out_3898775703065755064[5] = 0;
   out_3898775703065755064[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3898775703065755064[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3898775703065755064[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_3898775703065755064[9] = 0;
   out_3898775703065755064[10] = 0;
   out_3898775703065755064[11] = 0;
   out_3898775703065755064[12] = 0;
   out_3898775703065755064[13] = 0;
   out_3898775703065755064[14] = 0;
   out_3898775703065755064[15] = 0;
   out_3898775703065755064[16] = 0;
   out_3898775703065755064[17] = 0;
   out_3898775703065755064[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3898775703065755064[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3898775703065755064[20] = 0;
   out_3898775703065755064[21] = 0;
   out_3898775703065755064[22] = 0;
   out_3898775703065755064[23] = 0;
   out_3898775703065755064[24] = 0;
   out_3898775703065755064[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3898775703065755064[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_3898775703065755064[27] = 0;
   out_3898775703065755064[28] = 0;
   out_3898775703065755064[29] = 0;
   out_3898775703065755064[30] = 0;
   out_3898775703065755064[31] = 0;
   out_3898775703065755064[32] = 0;
   out_3898775703065755064[33] = 0;
   out_3898775703065755064[34] = 0;
   out_3898775703065755064[35] = 0;
   out_3898775703065755064[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3898775703065755064[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3898775703065755064[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3898775703065755064[39] = 0;
   out_3898775703065755064[40] = 0;
   out_3898775703065755064[41] = 0;
   out_3898775703065755064[42] = 0;
   out_3898775703065755064[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3898775703065755064[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_3898775703065755064[45] = 0;
   out_3898775703065755064[46] = 0;
   out_3898775703065755064[47] = 0;
   out_3898775703065755064[48] = 0;
   out_3898775703065755064[49] = 0;
   out_3898775703065755064[50] = 0;
   out_3898775703065755064[51] = 0;
   out_3898775703065755064[52] = 0;
   out_3898775703065755064[53] = 0;
   out_3898775703065755064[54] = 0;
   out_3898775703065755064[55] = 0;
   out_3898775703065755064[56] = 0;
   out_3898775703065755064[57] = 1;
   out_3898775703065755064[58] = 0;
   out_3898775703065755064[59] = 0;
   out_3898775703065755064[60] = 0;
   out_3898775703065755064[61] = 0;
   out_3898775703065755064[62] = 0;
   out_3898775703065755064[63] = 0;
   out_3898775703065755064[64] = 0;
   out_3898775703065755064[65] = 0;
   out_3898775703065755064[66] = dt;
   out_3898775703065755064[67] = 0;
   out_3898775703065755064[68] = 0;
   out_3898775703065755064[69] = 0;
   out_3898775703065755064[70] = 0;
   out_3898775703065755064[71] = 0;
   out_3898775703065755064[72] = 0;
   out_3898775703065755064[73] = 0;
   out_3898775703065755064[74] = 0;
   out_3898775703065755064[75] = 0;
   out_3898775703065755064[76] = 1;
   out_3898775703065755064[77] = 0;
   out_3898775703065755064[78] = 0;
   out_3898775703065755064[79] = 0;
   out_3898775703065755064[80] = 0;
   out_3898775703065755064[81] = 0;
   out_3898775703065755064[82] = 0;
   out_3898775703065755064[83] = 0;
   out_3898775703065755064[84] = 0;
   out_3898775703065755064[85] = dt;
   out_3898775703065755064[86] = 0;
   out_3898775703065755064[87] = 0;
   out_3898775703065755064[88] = 0;
   out_3898775703065755064[89] = 0;
   out_3898775703065755064[90] = 0;
   out_3898775703065755064[91] = 0;
   out_3898775703065755064[92] = 0;
   out_3898775703065755064[93] = 0;
   out_3898775703065755064[94] = 0;
   out_3898775703065755064[95] = 1;
   out_3898775703065755064[96] = 0;
   out_3898775703065755064[97] = 0;
   out_3898775703065755064[98] = 0;
   out_3898775703065755064[99] = 0;
   out_3898775703065755064[100] = 0;
   out_3898775703065755064[101] = 0;
   out_3898775703065755064[102] = 0;
   out_3898775703065755064[103] = 0;
   out_3898775703065755064[104] = dt;
   out_3898775703065755064[105] = 0;
   out_3898775703065755064[106] = 0;
   out_3898775703065755064[107] = 0;
   out_3898775703065755064[108] = 0;
   out_3898775703065755064[109] = 0;
   out_3898775703065755064[110] = 0;
   out_3898775703065755064[111] = 0;
   out_3898775703065755064[112] = 0;
   out_3898775703065755064[113] = 0;
   out_3898775703065755064[114] = 1;
   out_3898775703065755064[115] = 0;
   out_3898775703065755064[116] = 0;
   out_3898775703065755064[117] = 0;
   out_3898775703065755064[118] = 0;
   out_3898775703065755064[119] = 0;
   out_3898775703065755064[120] = 0;
   out_3898775703065755064[121] = 0;
   out_3898775703065755064[122] = 0;
   out_3898775703065755064[123] = 0;
   out_3898775703065755064[124] = 0;
   out_3898775703065755064[125] = 0;
   out_3898775703065755064[126] = 0;
   out_3898775703065755064[127] = 0;
   out_3898775703065755064[128] = 0;
   out_3898775703065755064[129] = 0;
   out_3898775703065755064[130] = 0;
   out_3898775703065755064[131] = 0;
   out_3898775703065755064[132] = 0;
   out_3898775703065755064[133] = 1;
   out_3898775703065755064[134] = 0;
   out_3898775703065755064[135] = 0;
   out_3898775703065755064[136] = 0;
   out_3898775703065755064[137] = 0;
   out_3898775703065755064[138] = 0;
   out_3898775703065755064[139] = 0;
   out_3898775703065755064[140] = 0;
   out_3898775703065755064[141] = 0;
   out_3898775703065755064[142] = 0;
   out_3898775703065755064[143] = 0;
   out_3898775703065755064[144] = 0;
   out_3898775703065755064[145] = 0;
   out_3898775703065755064[146] = 0;
   out_3898775703065755064[147] = 0;
   out_3898775703065755064[148] = 0;
   out_3898775703065755064[149] = 0;
   out_3898775703065755064[150] = 0;
   out_3898775703065755064[151] = 0;
   out_3898775703065755064[152] = 1;
   out_3898775703065755064[153] = 0;
   out_3898775703065755064[154] = 0;
   out_3898775703065755064[155] = 0;
   out_3898775703065755064[156] = 0;
   out_3898775703065755064[157] = 0;
   out_3898775703065755064[158] = 0;
   out_3898775703065755064[159] = 0;
   out_3898775703065755064[160] = 0;
   out_3898775703065755064[161] = 0;
   out_3898775703065755064[162] = 0;
   out_3898775703065755064[163] = 0;
   out_3898775703065755064[164] = 0;
   out_3898775703065755064[165] = 0;
   out_3898775703065755064[166] = 0;
   out_3898775703065755064[167] = 0;
   out_3898775703065755064[168] = 0;
   out_3898775703065755064[169] = 0;
   out_3898775703065755064[170] = 0;
   out_3898775703065755064[171] = 1;
   out_3898775703065755064[172] = 0;
   out_3898775703065755064[173] = 0;
   out_3898775703065755064[174] = 0;
   out_3898775703065755064[175] = 0;
   out_3898775703065755064[176] = 0;
   out_3898775703065755064[177] = 0;
   out_3898775703065755064[178] = 0;
   out_3898775703065755064[179] = 0;
   out_3898775703065755064[180] = 0;
   out_3898775703065755064[181] = 0;
   out_3898775703065755064[182] = 0;
   out_3898775703065755064[183] = 0;
   out_3898775703065755064[184] = 0;
   out_3898775703065755064[185] = 0;
   out_3898775703065755064[186] = 0;
   out_3898775703065755064[187] = 0;
   out_3898775703065755064[188] = 0;
   out_3898775703065755064[189] = 0;
   out_3898775703065755064[190] = 1;
   out_3898775703065755064[191] = 0;
   out_3898775703065755064[192] = 0;
   out_3898775703065755064[193] = 0;
   out_3898775703065755064[194] = 0;
   out_3898775703065755064[195] = 0;
   out_3898775703065755064[196] = 0;
   out_3898775703065755064[197] = 0;
   out_3898775703065755064[198] = 0;
   out_3898775703065755064[199] = 0;
   out_3898775703065755064[200] = 0;
   out_3898775703065755064[201] = 0;
   out_3898775703065755064[202] = 0;
   out_3898775703065755064[203] = 0;
   out_3898775703065755064[204] = 0;
   out_3898775703065755064[205] = 0;
   out_3898775703065755064[206] = 0;
   out_3898775703065755064[207] = 0;
   out_3898775703065755064[208] = 0;
   out_3898775703065755064[209] = 1;
   out_3898775703065755064[210] = 0;
   out_3898775703065755064[211] = 0;
   out_3898775703065755064[212] = 0;
   out_3898775703065755064[213] = 0;
   out_3898775703065755064[214] = 0;
   out_3898775703065755064[215] = 0;
   out_3898775703065755064[216] = 0;
   out_3898775703065755064[217] = 0;
   out_3898775703065755064[218] = 0;
   out_3898775703065755064[219] = 0;
   out_3898775703065755064[220] = 0;
   out_3898775703065755064[221] = 0;
   out_3898775703065755064[222] = 0;
   out_3898775703065755064[223] = 0;
   out_3898775703065755064[224] = 0;
   out_3898775703065755064[225] = 0;
   out_3898775703065755064[226] = 0;
   out_3898775703065755064[227] = 0;
   out_3898775703065755064[228] = 1;
   out_3898775703065755064[229] = 0;
   out_3898775703065755064[230] = 0;
   out_3898775703065755064[231] = 0;
   out_3898775703065755064[232] = 0;
   out_3898775703065755064[233] = 0;
   out_3898775703065755064[234] = 0;
   out_3898775703065755064[235] = 0;
   out_3898775703065755064[236] = 0;
   out_3898775703065755064[237] = 0;
   out_3898775703065755064[238] = 0;
   out_3898775703065755064[239] = 0;
   out_3898775703065755064[240] = 0;
   out_3898775703065755064[241] = 0;
   out_3898775703065755064[242] = 0;
   out_3898775703065755064[243] = 0;
   out_3898775703065755064[244] = 0;
   out_3898775703065755064[245] = 0;
   out_3898775703065755064[246] = 0;
   out_3898775703065755064[247] = 1;
   out_3898775703065755064[248] = 0;
   out_3898775703065755064[249] = 0;
   out_3898775703065755064[250] = 0;
   out_3898775703065755064[251] = 0;
   out_3898775703065755064[252] = 0;
   out_3898775703065755064[253] = 0;
   out_3898775703065755064[254] = 0;
   out_3898775703065755064[255] = 0;
   out_3898775703065755064[256] = 0;
   out_3898775703065755064[257] = 0;
   out_3898775703065755064[258] = 0;
   out_3898775703065755064[259] = 0;
   out_3898775703065755064[260] = 0;
   out_3898775703065755064[261] = 0;
   out_3898775703065755064[262] = 0;
   out_3898775703065755064[263] = 0;
   out_3898775703065755064[264] = 0;
   out_3898775703065755064[265] = 0;
   out_3898775703065755064[266] = 1;
   out_3898775703065755064[267] = 0;
   out_3898775703065755064[268] = 0;
   out_3898775703065755064[269] = 0;
   out_3898775703065755064[270] = 0;
   out_3898775703065755064[271] = 0;
   out_3898775703065755064[272] = 0;
   out_3898775703065755064[273] = 0;
   out_3898775703065755064[274] = 0;
   out_3898775703065755064[275] = 0;
   out_3898775703065755064[276] = 0;
   out_3898775703065755064[277] = 0;
   out_3898775703065755064[278] = 0;
   out_3898775703065755064[279] = 0;
   out_3898775703065755064[280] = 0;
   out_3898775703065755064[281] = 0;
   out_3898775703065755064[282] = 0;
   out_3898775703065755064[283] = 0;
   out_3898775703065755064[284] = 0;
   out_3898775703065755064[285] = 1;
   out_3898775703065755064[286] = 0;
   out_3898775703065755064[287] = 0;
   out_3898775703065755064[288] = 0;
   out_3898775703065755064[289] = 0;
   out_3898775703065755064[290] = 0;
   out_3898775703065755064[291] = 0;
   out_3898775703065755064[292] = 0;
   out_3898775703065755064[293] = 0;
   out_3898775703065755064[294] = 0;
   out_3898775703065755064[295] = 0;
   out_3898775703065755064[296] = 0;
   out_3898775703065755064[297] = 0;
   out_3898775703065755064[298] = 0;
   out_3898775703065755064[299] = 0;
   out_3898775703065755064[300] = 0;
   out_3898775703065755064[301] = 0;
   out_3898775703065755064[302] = 0;
   out_3898775703065755064[303] = 0;
   out_3898775703065755064[304] = 1;
   out_3898775703065755064[305] = 0;
   out_3898775703065755064[306] = 0;
   out_3898775703065755064[307] = 0;
   out_3898775703065755064[308] = 0;
   out_3898775703065755064[309] = 0;
   out_3898775703065755064[310] = 0;
   out_3898775703065755064[311] = 0;
   out_3898775703065755064[312] = 0;
   out_3898775703065755064[313] = 0;
   out_3898775703065755064[314] = 0;
   out_3898775703065755064[315] = 0;
   out_3898775703065755064[316] = 0;
   out_3898775703065755064[317] = 0;
   out_3898775703065755064[318] = 0;
   out_3898775703065755064[319] = 0;
   out_3898775703065755064[320] = 0;
   out_3898775703065755064[321] = 0;
   out_3898775703065755064[322] = 0;
   out_3898775703065755064[323] = 1;
}
void h_4(double *state, double *unused, double *out_5757694404171347634) {
   out_5757694404171347634[0] = state[6] + state[9];
   out_5757694404171347634[1] = state[7] + state[10];
   out_5757694404171347634[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_1176500981939648345) {
   out_1176500981939648345[0] = 0;
   out_1176500981939648345[1] = 0;
   out_1176500981939648345[2] = 0;
   out_1176500981939648345[3] = 0;
   out_1176500981939648345[4] = 0;
   out_1176500981939648345[5] = 0;
   out_1176500981939648345[6] = 1;
   out_1176500981939648345[7] = 0;
   out_1176500981939648345[8] = 0;
   out_1176500981939648345[9] = 1;
   out_1176500981939648345[10] = 0;
   out_1176500981939648345[11] = 0;
   out_1176500981939648345[12] = 0;
   out_1176500981939648345[13] = 0;
   out_1176500981939648345[14] = 0;
   out_1176500981939648345[15] = 0;
   out_1176500981939648345[16] = 0;
   out_1176500981939648345[17] = 0;
   out_1176500981939648345[18] = 0;
   out_1176500981939648345[19] = 0;
   out_1176500981939648345[20] = 0;
   out_1176500981939648345[21] = 0;
   out_1176500981939648345[22] = 0;
   out_1176500981939648345[23] = 0;
   out_1176500981939648345[24] = 0;
   out_1176500981939648345[25] = 1;
   out_1176500981939648345[26] = 0;
   out_1176500981939648345[27] = 0;
   out_1176500981939648345[28] = 1;
   out_1176500981939648345[29] = 0;
   out_1176500981939648345[30] = 0;
   out_1176500981939648345[31] = 0;
   out_1176500981939648345[32] = 0;
   out_1176500981939648345[33] = 0;
   out_1176500981939648345[34] = 0;
   out_1176500981939648345[35] = 0;
   out_1176500981939648345[36] = 0;
   out_1176500981939648345[37] = 0;
   out_1176500981939648345[38] = 0;
   out_1176500981939648345[39] = 0;
   out_1176500981939648345[40] = 0;
   out_1176500981939648345[41] = 0;
   out_1176500981939648345[42] = 0;
   out_1176500981939648345[43] = 0;
   out_1176500981939648345[44] = 1;
   out_1176500981939648345[45] = 0;
   out_1176500981939648345[46] = 0;
   out_1176500981939648345[47] = 1;
   out_1176500981939648345[48] = 0;
   out_1176500981939648345[49] = 0;
   out_1176500981939648345[50] = 0;
   out_1176500981939648345[51] = 0;
   out_1176500981939648345[52] = 0;
   out_1176500981939648345[53] = 0;
}
void h_10(double *state, double *unused, double *out_7148837695165663694) {
   out_7148837695165663694[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_7148837695165663694[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_7148837695165663694[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_7678000714288302137) {
   out_7678000714288302137[0] = 0;
   out_7678000714288302137[1] = 9.8100000000000005*cos(state[1]);
   out_7678000714288302137[2] = 0;
   out_7678000714288302137[3] = 0;
   out_7678000714288302137[4] = -state[8];
   out_7678000714288302137[5] = state[7];
   out_7678000714288302137[6] = 0;
   out_7678000714288302137[7] = state[5];
   out_7678000714288302137[8] = -state[4];
   out_7678000714288302137[9] = 0;
   out_7678000714288302137[10] = 0;
   out_7678000714288302137[11] = 0;
   out_7678000714288302137[12] = 1;
   out_7678000714288302137[13] = 0;
   out_7678000714288302137[14] = 0;
   out_7678000714288302137[15] = 1;
   out_7678000714288302137[16] = 0;
   out_7678000714288302137[17] = 0;
   out_7678000714288302137[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_7678000714288302137[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_7678000714288302137[20] = 0;
   out_7678000714288302137[21] = state[8];
   out_7678000714288302137[22] = 0;
   out_7678000714288302137[23] = -state[6];
   out_7678000714288302137[24] = -state[5];
   out_7678000714288302137[25] = 0;
   out_7678000714288302137[26] = state[3];
   out_7678000714288302137[27] = 0;
   out_7678000714288302137[28] = 0;
   out_7678000714288302137[29] = 0;
   out_7678000714288302137[30] = 0;
   out_7678000714288302137[31] = 1;
   out_7678000714288302137[32] = 0;
   out_7678000714288302137[33] = 0;
   out_7678000714288302137[34] = 1;
   out_7678000714288302137[35] = 0;
   out_7678000714288302137[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_7678000714288302137[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_7678000714288302137[38] = 0;
   out_7678000714288302137[39] = -state[7];
   out_7678000714288302137[40] = state[6];
   out_7678000714288302137[41] = 0;
   out_7678000714288302137[42] = state[4];
   out_7678000714288302137[43] = -state[3];
   out_7678000714288302137[44] = 0;
   out_7678000714288302137[45] = 0;
   out_7678000714288302137[46] = 0;
   out_7678000714288302137[47] = 0;
   out_7678000714288302137[48] = 0;
   out_7678000714288302137[49] = 0;
   out_7678000714288302137[50] = 1;
   out_7678000714288302137[51] = 0;
   out_7678000714288302137[52] = 0;
   out_7678000714288302137[53] = 1;
}
void h_13(double *state, double *unused, double *out_5265435657692940402) {
   out_5265435657692940402[0] = state[3];
   out_5265435657692940402[1] = state[4];
   out_5265435657692940402[2] = state[5];
}
void H_13(double *state, double *unused, double *out_8787132190256349274) {
   out_8787132190256349274[0] = 0;
   out_8787132190256349274[1] = 0;
   out_8787132190256349274[2] = 0;
   out_8787132190256349274[3] = 1;
   out_8787132190256349274[4] = 0;
   out_8787132190256349274[5] = 0;
   out_8787132190256349274[6] = 0;
   out_8787132190256349274[7] = 0;
   out_8787132190256349274[8] = 0;
   out_8787132190256349274[9] = 0;
   out_8787132190256349274[10] = 0;
   out_8787132190256349274[11] = 0;
   out_8787132190256349274[12] = 0;
   out_8787132190256349274[13] = 0;
   out_8787132190256349274[14] = 0;
   out_8787132190256349274[15] = 0;
   out_8787132190256349274[16] = 0;
   out_8787132190256349274[17] = 0;
   out_8787132190256349274[18] = 0;
   out_8787132190256349274[19] = 0;
   out_8787132190256349274[20] = 0;
   out_8787132190256349274[21] = 0;
   out_8787132190256349274[22] = 1;
   out_8787132190256349274[23] = 0;
   out_8787132190256349274[24] = 0;
   out_8787132190256349274[25] = 0;
   out_8787132190256349274[26] = 0;
   out_8787132190256349274[27] = 0;
   out_8787132190256349274[28] = 0;
   out_8787132190256349274[29] = 0;
   out_8787132190256349274[30] = 0;
   out_8787132190256349274[31] = 0;
   out_8787132190256349274[32] = 0;
   out_8787132190256349274[33] = 0;
   out_8787132190256349274[34] = 0;
   out_8787132190256349274[35] = 0;
   out_8787132190256349274[36] = 0;
   out_8787132190256349274[37] = 0;
   out_8787132190256349274[38] = 0;
   out_8787132190256349274[39] = 0;
   out_8787132190256349274[40] = 0;
   out_8787132190256349274[41] = 1;
   out_8787132190256349274[42] = 0;
   out_8787132190256349274[43] = 0;
   out_8787132190256349274[44] = 0;
   out_8787132190256349274[45] = 0;
   out_8787132190256349274[46] = 0;
   out_8787132190256349274[47] = 0;
   out_8787132190256349274[48] = 0;
   out_8787132190256349274[49] = 0;
   out_8787132190256349274[50] = 0;
   out_8787132190256349274[51] = 0;
   out_8787132190256349274[52] = 0;
   out_8787132190256349274[53] = 0;
}
void h_14(double *state, double *unused, double *out_7666279288325212098) {
   out_7666279288325212098[0] = state[6];
   out_7666279288325212098[1] = state[7];
   out_7666279288325212098[2] = state[8];
}
void H_14(double *state, double *unused, double *out_1906287450355723951) {
   out_1906287450355723951[0] = 0;
   out_1906287450355723951[1] = 0;
   out_1906287450355723951[2] = 0;
   out_1906287450355723951[3] = 0;
   out_1906287450355723951[4] = 0;
   out_1906287450355723951[5] = 0;
   out_1906287450355723951[6] = 1;
   out_1906287450355723951[7] = 0;
   out_1906287450355723951[8] = 0;
   out_1906287450355723951[9] = 0;
   out_1906287450355723951[10] = 0;
   out_1906287450355723951[11] = 0;
   out_1906287450355723951[12] = 0;
   out_1906287450355723951[13] = 0;
   out_1906287450355723951[14] = 0;
   out_1906287450355723951[15] = 0;
   out_1906287450355723951[16] = 0;
   out_1906287450355723951[17] = 0;
   out_1906287450355723951[18] = 0;
   out_1906287450355723951[19] = 0;
   out_1906287450355723951[20] = 0;
   out_1906287450355723951[21] = 0;
   out_1906287450355723951[22] = 0;
   out_1906287450355723951[23] = 0;
   out_1906287450355723951[24] = 0;
   out_1906287450355723951[25] = 1;
   out_1906287450355723951[26] = 0;
   out_1906287450355723951[27] = 0;
   out_1906287450355723951[28] = 0;
   out_1906287450355723951[29] = 0;
   out_1906287450355723951[30] = 0;
   out_1906287450355723951[31] = 0;
   out_1906287450355723951[32] = 0;
   out_1906287450355723951[33] = 0;
   out_1906287450355723951[34] = 0;
   out_1906287450355723951[35] = 0;
   out_1906287450355723951[36] = 0;
   out_1906287450355723951[37] = 0;
   out_1906287450355723951[38] = 0;
   out_1906287450355723951[39] = 0;
   out_1906287450355723951[40] = 0;
   out_1906287450355723951[41] = 0;
   out_1906287450355723951[42] = 0;
   out_1906287450355723951[43] = 0;
   out_1906287450355723951[44] = 1;
   out_1906287450355723951[45] = 0;
   out_1906287450355723951[46] = 0;
   out_1906287450355723951[47] = 0;
   out_1906287450355723951[48] = 0;
   out_1906287450355723951[49] = 0;
   out_1906287450355723951[50] = 0;
   out_1906287450355723951[51] = 0;
   out_1906287450355723951[52] = 0;
   out_1906287450355723951[53] = 0;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_4, H_4, NULL, in_z, in_R, in_ea, MAHA_THRESH_4);
}
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_10, H_10, NULL, in_z, in_R, in_ea, MAHA_THRESH_10);
}
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_13, H_13, NULL, in_z, in_R, in_ea, MAHA_THRESH_13);
}
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_14, H_14, NULL, in_z, in_R, in_ea, MAHA_THRESH_14);
}
void pose_err_fun(double *nom_x, double *delta_x, double *out_7427568380674083111) {
  err_fun(nom_x, delta_x, out_7427568380674083111);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_4239682945673382461) {
  inv_err_fun(nom_x, true_x, out_4239682945673382461);
}
void pose_H_mod_fun(double *state, double *out_422339979884935738) {
  H_mod_fun(state, out_422339979884935738);
}
void pose_f_fun(double *state, double dt, double *out_505535942216175106) {
  f_fun(state,  dt, out_505535942216175106);
}
void pose_F_fun(double *state, double dt, double *out_3898775703065755064) {
  F_fun(state,  dt, out_3898775703065755064);
}
void pose_h_4(double *state, double *unused, double *out_5757694404171347634) {
  h_4(state, unused, out_5757694404171347634);
}
void pose_H_4(double *state, double *unused, double *out_1176500981939648345) {
  H_4(state, unused, out_1176500981939648345);
}
void pose_h_10(double *state, double *unused, double *out_7148837695165663694) {
  h_10(state, unused, out_7148837695165663694);
}
void pose_H_10(double *state, double *unused, double *out_7678000714288302137) {
  H_10(state, unused, out_7678000714288302137);
}
void pose_h_13(double *state, double *unused, double *out_5265435657692940402) {
  h_13(state, unused, out_5265435657692940402);
}
void pose_H_13(double *state, double *unused, double *out_8787132190256349274) {
  H_13(state, unused, out_8787132190256349274);
}
void pose_h_14(double *state, double *unused, double *out_7666279288325212098) {
  h_14(state, unused, out_7666279288325212098);
}
void pose_H_14(double *state, double *unused, double *out_1906287450355723951) {
  H_14(state, unused, out_1906287450355723951);
}
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
}

const EKF pose = {
  .name = "pose",
  .kinds = { 4, 10, 13, 14 },
  .feature_kinds = {  },
  .f_fun = pose_f_fun,
  .F_fun = pose_F_fun,
  .err_fun = pose_err_fun,
  .inv_err_fun = pose_inv_err_fun,
  .H_mod_fun = pose_H_mod_fun,
  .predict = pose_predict,
  .hs = {
    { 4, pose_h_4 },
    { 10, pose_h_10 },
    { 13, pose_h_13 },
    { 14, pose_h_14 },
  },
  .Hs = {
    { 4, pose_H_4 },
    { 10, pose_H_10 },
    { 13, pose_H_13 },
    { 14, pose_H_14 },
  },
  .updates = {
    { 4, pose_update_4 },
    { 10, pose_update_10 },
    { 13, pose_update_13 },
    { 14, pose_update_14 },
  },
  .Hes = {
  },
  .sets = {
  },
  .extra_routines = {
  },
};

ekf_lib_init(pose)
